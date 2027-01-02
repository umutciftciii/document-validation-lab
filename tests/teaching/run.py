"""Belge tanıtmanın ölçümü: aynı belgeler örneksiz ve örnekle, ürünün çıkarıcısıyla okunur.

    python -m tests.teaching.run read <set> <metinler> <yanıtlar> <model adresi> [--ornekli]
    python -m tests.teaching.run score <set> <yanıtlar>... [-v]

<metinler>, belgelerin `DocumentText` çıktılarıdır: <set>-<belge>.json.
"""

from __future__ import annotations

import json
import sys
import time
import unicodedata
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

from docflow_contracts.layers import ExtractionInvalid
from docflow_contracts.types import (
    DocumentSchema,
    DocumentText,
    Example,
    Extraction,
    FieldValue,
    ValueType,
)
from docflow_worker.layers.extraction.examples import nearest
from docflow_worker.layers.extraction.hybrid import layout_text
from docflow_worker.layers.extraction.local import LocalExtractor
from docflow_worker.layers.extraction.reading import Reading

from tests.exam.run import load_schema

from .schemas import FORM, WAYBILL

SCHEMAS = {"irsaliye": WAYBILL, "basvuru_formu": FORM, "invoice": load_schema()}
Item = dict[str, Any]


def documents(name: str) -> list[Item]:
    path = Path(__file__).parent / f"cevaplar-{name}.json"
    found: list[Item] = json.loads(path.read_text())["documents"]
    return found


def approved(cell: Item) -> FieldValue:
    return FieldValue.model_validate(
        {key: cell[key] for key in ("value", "raw_value", "missing_reason")}
    )


def example(item: Item, text: DocumentText) -> Example:
    return Example(
        layout=layout_text(Reading(text)),
        fields={name: approved(cell) for name, cell in item["fields"].items()},
        tables={
            name: [{key: approved(cell) for key, cell in row.items()} for row in rows]
            for name, rows in item["tables"].items()
        },
    )


def read(name: str, texts: Path, out: Path, url: str, taught: bool) -> None:
    items = documents(name)
    text = {
        item["file"]: DocumentText.model_validate_json(
            (texts / f"{name}-{item['file']}.json").read_text()
        )
        for item in items
    }
    out.mkdir(parents=True, exist_ok=True)
    extractor = LocalExtractor(url)
    for item in items:
        target = out / f"{item['file']}.json"
        if item["teach"] or target.exists():
            continue
        # Ürün, şemanın bütün örneklerini görür; aynı tasarımı kendisi seçer.
        shown = [(x, example(x, text[x["file"]])) for x in items if x["teach"] and taught]
        shown = [(x, found) for x, found in shown if x["type"] == item["type"]]
        examples = [found for _, found in shown]
        chosen = nearest(layout_text(Reading(text[item["file"]])), examples)
        design = next((x["design"] for x, found in shown if found is chosen), None)
        started = time.monotonic()
        try:
            found = extractor.extract(text[item["file"]], SCHEMAS[item["type"]], (), examples)
        except ExtractionInvalid:
            found = Extraction(fields={}, tables={})
        seconds = round(time.monotonic() - started, 1)
        record = {"seconds": seconds, "example": design, "result": found.model_dump(mode="json")}
        target.write_text(json.dumps(record, ensure_ascii=False))
        print(item["file"], design, seconds, flush=True)


def plain(value: object) -> str:
    """Harf büyüklüğü ve boşluk fark sayılmaz."""
    text = unicodedata.normalize("NFKC", str(value)).replace("İ", "i").casefold()
    return "".join(text.split())


def cells(schema: DocumentSchema, item: Item, result: Item) -> Iterator[tuple[str, Any, Any, bool]]:
    """Alanın yolu, okunan ve doğru değeri. Eksik ya da fazla satırın hücreleri de sayılır."""
    for field in schema.fields:
        found = (result["fields"].get(field.name) or {"value": None})["value"]
        value = item["fields"][field.name]["value"]
        yield field.name, found, value, correct(found, value, field.type)
    for table in schema.tables:
        rows, true = result["tables"].get(table.name, []), item["tables"][table.name]
        for index in range(max(len(rows), len(true))):
            for column in table.columns:
                found = rows[index][column.name]["value"] if index < len(rows) else None
                value = true[index][column.name]["value"] if index < len(true) else None
                path = f"{table.name}[{index}].{column.name}"
                yield path, found, value, correct(found, value, column.type)


def correct(found: object, true: object, kind: ValueType) -> bool:
    if found is None or true is None:
        return found is true
    if kind == "decimal":
        return Decimal(str(found)) == Decimal(str(true))
    return plain(found) == plain(true)


def score(name: str, folders: list[Path], verbose: bool) -> None:
    for folder in folders:
        totals: dict[str, list[int]] = {}
        seconds = []
        for item in documents(name):
            if item["teach"]:
                continue
            record = json.loads((folder / f"{item['file']}.json").read_text())
            seconds.append(record["seconds"])
            rows = list(cells(SCHEMAS[item["type"]], item, record["result"]))
            wrong = [row for row in rows if not row[3]]
            filled = sum(1 for _, found, *_ in wrong if found is not None)
            for key in (item["type"], "hepsi"):
                total = totals.setdefault(key, [0, 0, 0, 0, 0])
                counts = (len(rows) - len(wrong), len(rows), not wrong, 1, filled)
                totals[key] = [one + int(more) for one, more in zip(total, counts, strict=True)]
            if verbose:
                for path, found, true, _ in wrong:
                    print(f"  {item['file']} {path}: {found!r}, doğrusu {true!r}")
        print(f"{folder.name}: belge başına {sum(seconds) / len(seconds):.0f} sn")
        for key, (right, asked, whole, count, filled) in totals.items():
            print(f"  {key}: değer {right}/{asked}, belge {whole}/{count}, yanlış dolu {filled}")


def main(arguments: list[str]) -> None:
    flags = {value for value in arguments if value.startswith("-")}
    command, name, *rest = [value for value in arguments if value not in flags]
    if command == "read":
        read(name, Path(rest[0]), Path(rest[1]), rest[2], "--ornekli" in flags)
    else:
        score(name, [Path(value) for value in rest], "-v" in flags)


if __name__ == "__main__":
    main(sys.argv[1:])
