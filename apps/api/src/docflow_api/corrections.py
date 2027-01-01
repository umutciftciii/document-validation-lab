"""Kişinin düzeltmesini son revizyonun hücrelerine uygular. Veritabanına ve kurallara dokunmaz."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from docflow_contracts.types import (
    DocumentSchema,
    Evidence,
    Extraction,
    FieldDefinition,
    FieldValue,
    MissingReason,
)
from docflow_validation.basic import has_format
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from docflow_api.errors import ApiError, invalid

CELL = re.compile(r"(?P<table>[a-z0-9_]+)\[(?P<row>[0-9]{1,6})\]\.(?P<column>[a-z0-9_]+)")
MAX_ITEMS = 500
MANUAL = Evidence(source="manual", page=None, bbox=None, excerpt=None)

type Value = str | int | bool | None
type Cells = dict[str, FieldValue]
type Text = Annotated[str, Field(max_length=2000)]


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Annotated[
        str,
        Field(pattern=r"^[a-z][a-z0-9_]*(\[(0|[1-9][0-9]*)\]\.[a-z][a-z0-9_]*)?$", max_length=160),
    ]
    value: StrictBool | StrictInt | Text | None
    missing_reason: MissingReason | None = None

    @model_validator(mode="after")
    def _value_or_reason(self) -> Self:
        if (self.value is None) != (self.missing_reason is not None):
            raise ValueError("değer ya da eksiklik nedeni, yalnızca biri bulunur")
        return self


type RowPath = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\[(0|[1-9][0-9]*)\]$", max_length=80)]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["save", "approve", "reject"]
    expected_revision: Annotated[int, Field(ge=1, le=2**31 - 1)]
    reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    changes: Annotated[list[Change], Field(max_length=MAX_ITEMS)] = []
    removed_rows: Annotated[list[RowPath], Field(max_length=MAX_ITEMS)] = []

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        edits = bool(self.changes or self.removed_rows)
        if self.action == "save" and not edits:
            raise ValueError("kaydedilecek değişiklik yok")
        if self.action == "reject" and (edits or self.reason is None):
            raise ValueError("ret açıklama ister ve değişiklik taşımaz")
        paths = [change.path for change in self.changes]
        if len(set(paths)) < len(paths) or len(set(self.removed_rows)) < len(self.removed_rows):
            raise ValueError("aynı yol iki kez verilmiş")
        return self


@dataclass(frozen=True)
class Edit:
    """Geçmişe yazılan değişiklik. `path` değişiklikten önceki satır numarasını taşır."""

    path: str
    old: Value
    new: Value


def correct(
    cells: Cells, request: ReviewRequest, schema: DocumentSchema, kept_reasons: Sequence[str] = ()
) -> tuple[Extraction, list[Edit]]:
    """Düzeltilmiş alanlar ve gerçekten değişenler. Hatalı yol veya biçim bütün isteği düşürür."""
    fields = {field.name: field for field in schema.fields}
    columns = {table.name: {c.name: c for c in table.columns} for table in schema.tables}
    values = {name: cells[name] for name in fields if name in cells}
    rows: dict[str, dict[int, Cells]] = {name: {} for name in columns}
    for path, cell in cells.items():
        if match := CELL.fullmatch(path):
            rows[match["table"]].setdefault(int(match["row"]), {})[match["column"]] = cell
    before = {name: len(found) for name, found in rows.items()}

    edits: list[Edit] = []
    for change in request.changes:
        target, definition = _target(change.path, fields, columns, values, rows)
        name = definition.name
        if change.value is not None and not has_format(change.value, definition.type):
            raise _wrong(change.path, "invalid_format")
        old = target.get(name)
        new = (
            FieldValue(value=change.value, evidence=MANUAL)
            if change.missing_reason is None
            else FieldValue.missing(change.missing_reason)
        )
        if old is not None and _same(old, new):
            continue
        target[name] = new
        edits.append(Edit(change.path, None if old is None else old.value, new.value))

    removed = [_row(path, before) for path in request.removed_rows]
    for table, index in removed:
        prefix = f"{table}[{index}]."
        if any(change.path.startswith(prefix) for change in request.changes):
            raise _wrong(f"{table}[{index}]", "removed_row_changed")
        edits += [
            Edit(prefix + name, cell.value, None)
            for name, cell in rows[table].pop(index).items()
            if cell.value is not None
        ]
    for table, found in rows.items():
        added = sorted(index for index in found if index >= before[table])
        if added != list(range(before[table], before[table] + len(added))):
            raise _wrong(table, "row_gap")
        for cell_row in found.values():
            for name in columns[table].keys() - cell_row.keys():
                cell_row[name] = FieldValue.missing("not_found")
    return (
        Extraction.model_validate(
            {
                "fields": values,
                "tables": {t: [found[i] for i in sorted(found)] for t, found in rows.items()},
                "reasons": list(kept_reasons),
            }
        ),
        edits,
    )


def _same(old: FieldValue, new: FieldValue) -> bool:
    """`1` ile `True` Python'da eşittir; türü de karşılaştırılır."""
    return (type(old.value), old.value, old.missing_reason) == (
        type(new.value),
        new.value,
        new.missing_reason,
    )


def _target(
    path: str,
    fields: dict[str, FieldDefinition],
    columns: dict[str, dict[str, FieldDefinition]],
    values: Cells,
    rows: dict[str, dict[int, Cells]],
) -> tuple[Cells, FieldDefinition]:
    if path in fields:
        return values, fields[path]
    match = CELL.fullmatch(path)
    if match is None or match["column"] not in columns.get(match["table"], {}):
        raise _wrong(path, "unknown_path")
    row = rows[match["table"]].setdefault(int(match["row"]), {})
    return row, columns[match["table"]][match["column"]]


def _row(path: str, before: dict[str, int]) -> tuple[str, int]:
    table, _, rest = path.partition("[")
    index = int(rest[:-1]) if len(rest) <= 7 else MAX_ITEMS**2
    if index >= before.get(table, 0):
        raise _wrong(path, "unknown_path")
    return table, index


def _wrong(path: str, kind: str) -> ApiError:
    return invalid("Düzeltme kabul edilmedi.", {"errors": [{"path": path, "type": kind}]})
