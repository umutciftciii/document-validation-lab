"""Çıkarılan sonucu cevap anahtarıyla karşılaştırır."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Protocol

from docflow_contracts.layers import ExtractionInvalid
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction, FieldValue
from docflow_worker.layers.validation.basic import BasicValidator

from tests.samples.layouts import Cell

RIGHT = {"dogru", "bos"}


def normal(value: object, kind: str) -> object:
    """Boşluk ve büyük-küçük harf farkı hata sayılmaz; Türkçe harf farkı sayılır."""
    if kind == "decimal":
        return Decimal(str(value))
    text = str(value).replace("İ", "i").replace("I", "ı").lower()
    return "".join(text.split())


def outcome(expected: Cell, found: FieldValue | None) -> str:
    """`dogru`, `eksik`, `yanlis` (dolu ama hatalı), `bos` veya `uydurma` (belgede değer yoksa)."""
    value = None if found is None else found.value
    if expected.value is None:
        return "bos" if value is None else "uydurma"
    if value is None:
        return "eksik"
    kind = expected.value_type
    right = {normal(answer, kind) for answer in (expected.value, *expected.accepted)}
    return "dogru" if normal(value, kind) in right else "yanlis"


def match_rows(
    expected: list[dict[str, Cell]], found: list[dict[str, FieldValue]]
) -> list[tuple[int, int]]:
    """Sırayı koruyan en uzun eşleşme. Satır, tutarı veya açıklaması tutuyorsa bulunmuştur."""

    def same(want: dict[str, Cell], got: dict[str, FieldValue]) -> bool:
        return any(
            outcome(want[name], got.get(name)) == "dogru"
            for name in ("line_total", "description")
            if name in want
        )

    best = [[0] * (len(found) + 1) for _ in range(len(expected) + 1)]
    for i in reversed(range(len(expected))):
        for j in reversed(range(len(found))):
            hit = 1 + best[i + 1][j + 1] if same(expected[i], found[j]) else 0
            best[i][j] = max(hit, best[i + 1][j], best[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < len(expected) and j < len(found):
        if same(expected[i], found[j]) and best[i][j] == 1 + best[i + 1][j + 1]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def was_read(cell: Cell, text: DocumentText) -> bool:
    """Kurallardan bağımsız: değerin ham metni, belgedeki yerinde eksiksiz okunmuş mu?"""
    if cell.raw is None or cell.box is None or cell.page is None:
        raise ValueError("belgede olmayan değer")
    x0, y0, x1, y1 = cell.box
    slack = (y1 - y0) / 2
    words = [
        word
        for word in text.pages[cell.page - 1].words
        if x0 - slack <= (word.bbox[0] + word.bbox[2]) / 2 <= x1 + slack
        and y0 - slack / 2 <= (word.bbox[1] + word.bbox[3]) / 2 <= y1 + slack / 2
    ]
    # Satır sırası motorlar arasında değişir; harfler sırasız karşılaştırılır.
    seen = Counter(normal("".join(word.text for word in words), "string"))  # type: ignore[call-overload]
    return not Counter(normal(cell.raw, "string")) - seen  # type: ignore[call-overload]


class Document(Protocol):
    """Cevabı bilinen belge: sentetik örnek veya sınav belgesi."""

    @property
    def fields(self) -> dict[str, Cell]: ...
    @property
    def rows(self) -> list[dict[str, Cell]]: ...


def score(
    sample: Document, text: DocumentText, extraction: Extraction, schema: DocumentSchema
) -> dict[str, Any]:
    cells: dict[str, Counter[str]] = {
        name: Counter([outcome(cell, extraction.fields.get(name))])
        for name, cell in sample.fields.items()
    }
    found = extraction.tables.get("line_items", [])
    pairs = match_rows(sample.rows, found)
    matched = dict(pairs)
    for index, row in enumerate(sample.rows):
        got: Mapping[str, FieldValue] = found[matched[index]] if index in matched else {}
        for name, cell in row.items():
            cells.setdefault(f"line_items.{name}", Counter())[outcome(cell, got.get(name))] += 1
    present = [
        cell
        for cell in [*sample.fields.values(), *(c for row in sample.rows for c in row.values())]
        if cell.value is not None and cell.box is not None
    ]
    values = [*extraction.fields.values(), *(v for row in found for v in row.values())]
    filled = [value for value in values if value.value is not None]
    try:
        checked = BasicValidator().validate(extraction, schema)
        every = [*checked.fields.values()]
        every += [f for rows in checked.tables.values() for row in rows for f in row.values()]
        valid = not any("INVALID_FORMAT" in field.codes for field in every)
    except ExtractionInvalid:
        valid = False
    fields_exact = all(set(cells[name]) <= RIGHT for name in sample.fields)
    rows_exact = len(pairs) == len(sample.rows) == len(found) and all(
        set(counts) <= RIGHT for name, counts in cells.items() if name not in sample.fields
    )
    return {
        # Uçtan uca ölçüt: tek hatalı, eksik veya uydurma değer belgeyi düşürür.
        "exact": fields_exact and rows_exact,
        "fields_exact": fields_exact,
        "cells": {name: dict(counts) for name, counts in cells.items()},
        "rows": {"expected": len(sample.rows), "matched": len(pairs), "found": len(found)},
        "read": {"expected": len(present), "read": sum(was_read(cell, text) for cell in present)},
        "filled": len(filled),
        "without_evidence": sum(value.evidence is None for value in filled),
        "valid": valid,
    }
