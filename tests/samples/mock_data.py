"""Mock OCR ve mock çıkarıcının cevap dosyalarını sentetik setten üretir.

    uv run python -m tests.samples.mock_data

Set değişince yeniden çalıştırılır; güncel olduklarını `test_mock_data.py` denetler.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from docflow_contracts.types import Code, DocumentText, Evidence, FieldValue, Page, Word

from .generate import Sample, generate
from .layouts import LAYOUTS, Cell
from .others import make_waybill

LAYERS = Path(__file__).resolve().parents[2] / "apps/worker/src/docflow_worker/layers"
PAGES = LAYERS / "ocr" / "mock_pages.json"
ANSWERS = LAYERS / "extraction" / "mock_answers.json"


def rounded(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = (round(min(max(edge, 0), 1), 4) for edge in box)
    return x0, y0, x1, y1


def text_of(sample: Sample) -> DocumentText:
    """Yalnızca başlık ve alan değerleri; belgedeki metnin tamamı değildir."""
    words: dict[int, list[Word]] = {number: [] for number in range(1, sample.pages + 1)}
    title = LAYOUTS[sample.layout].labels["title"]
    words[1].append(Word(text=title, bbox=(0, 0, 1, 0.1)))
    for cell in [*sample.fields.values(), *(c for row in sample.rows for c in row.values())]:
        if cell.raw is not None and cell.box is not None and cell.page is not None:
            words[cell.page].append(Word(text=cell.raw, bbox=rounded(cell.box)))
    source: Any = "text_layer" if sample.quality is None else "ocr"
    text = DocumentText(
        pages=[Page(number=n, source=source, words=found) for n, found in words.items()]
    )
    if sample.invoice.qr is not None:
        text.pages[-1].codes.append(Code(text=json.dumps(sample.invoice.qr), bbox=(0, 0, 1, 1)))
    return text


def answer(cell: Cell, text: DocumentText) -> dict[str, Any]:
    if cell.value is None:
        value = FieldValue.model_validate({"value": None, "missing_reason": cell.missing_reason})
    else:
        value = FieldValue(
            value=cell.value,
            raw_value=cell.raw,
            evidence=Evidence(
                source=text.pages[0].source,
                page=cell.page,
                bbox=None if cell.box is None else rounded(cell.box),
                excerpt=None if cell.raw is None else cell.raw[:500],
            ),
        )
    return value.model_dump(exclude_defaults=True) | {"value": cell.value}


def build() -> tuple[dict[str, Any], dict[str, Any]]:
    pages, answers = {}, {}
    for sample in generate():
        text = text_of(sample)
        pages[hashlib.sha256(sample.content).hexdigest()] = text.model_dump(exclude_defaults=True)
        assert text.digest not in answers
        answers[text.digest] = {
            "schema": ["invoice", 1],
            "fields": {name: answer(cell, text) for name, cell in sample.fields.items()},
            "tables": {
                "line_items": [
                    {name: answer(cell, text) for name, cell in row.items()} for row in sample.rows
                ]
            },
        }
    content, lines = make_waybill()
    found = [Word(text=t, bbox=rounded(box)) for t, box in lines]
    waybill = DocumentText(pages=[Page(number=1, source="text_layer", words=found)])
    pages[hashlib.sha256(content).hexdigest()] = waybill.model_dump(exclude_defaults=True)
    return pages, answers


def dump(value: dict[str, Any]) -> str:
    """Belge başına bir satır: farklar okunur kalır."""

    def lines() -> Iterator[str]:
        for key in sorted(value):
            body = json.dumps(value[key], ensure_ascii=False, separators=(",", ":"))
            yield f'"{key}":{body}'

    return "{\n" + ",\n".join(lines()) + "\n}\n"


if __name__ == "__main__":
    for path, value in zip((PAGES, ANSWERS), build(), strict=True):
        path.write_text(dump(value), encoding="utf-8")
        print(f"{path.name}: {path.stat().st_size // 1024} KB")
