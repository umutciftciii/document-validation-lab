"""Sınav setinin kendisi doğru mu? Çıkarıcı burada çalıştırılmaz (README.md)."""

from __future__ import annotations

import io
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction, FieldValue

from tests.ocr_benchmark.engines import TextLayer
from tests.ocr_benchmark.score import score, was_read
from tests.samples.layouts import Cell

from .documents import FAULTY, SETS, ExamDocument, answers, cells, checked, turkish
from .documents import ROOT as FILES

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = DocumentSchema.model_validate_json(
    (ROOT / "packages/contracts/schemas/invoice.v1.json").read_text(encoding="utf-8")
)
DOCUMENTS = [d for name in SETS if (FILES / name).exists() for d in turkish(name)]
needs_files = pytest.mark.skipif(not DOCUMENTS, reason="sınav belgeleri bu makinede yok")


@pytest.mark.parametrize("name", SETS)
def test_set_is_complete(name: str) -> None:
    assert Counter(item["quality"] for item in answers(name)) == {
        None: 20,
        "tarama": 9,
        "foto": 8,
        "temiz": 3,
    }


def test_images_hold_the_whole_document() -> None:
    """Görüntü tek sayfadır; ikinci sayfaya taşan belgenin cevabı görüntüde bulunmaz."""
    spilled = {
        item["file"]
        for name in SETS
        for item in answers(name)
        if not item["file"].endswith(".pdf") and item["pages"] > 1
    }
    assert spilled == FAULTY


def test_changed_file_is_not_read(tmp_path: Path) -> None:
    (tmp_path / "a.pdf").write_bytes(b"x")
    with pytest.raises(ValueError, match="dondurulan"):
        checked(tmp_path / "a.pdf", "0" * 64)


def printed(cell: Cell, text: DocumentText) -> bool:
    """Bazı gerçek tasarımlar birimi sayıya bitişik basar (`40Saat`); kelime kutudan geniştir."""
    if was_read(cell, text):
        return True
    assert cell.box is not None
    assert cell.page is not None
    x, y = (cell.box[0] + cell.box[2]) / 2, (cell.box[1] + cell.box[3]) / 2
    return any(
        (cell.raw or "") in word.text
        and word.bbox[0] <= x <= word.bbox[2]
        and word.bbox[1] <= y <= word.bbox[3]
        for word in text.pages[cell.page - 1].words
    )


@needs_files
def test_answers_are_printed_where_they_say() -> None:
    for document in DOCUMENTS:
        if document.group != "metin katmanı":
            continue
        file = SourceFile(
            io.BytesIO(document.content), document.mime_type, bytes(32), document.pages
        )
        text = TextLayer().read(file)
        named = [*document.fields.items(), *(item for row in document.rows for item in row.items())]
        missing = [name for name, cell in named if cell.raw and not printed(cell, text)]
        assert missing == [], document.name


@pytest.mark.parametrize("name", SETS)
def test_amounts_add_up(name: str) -> None:
    for item in answers(name):
        fields = cells(item["fields"])
        rows = [cells(row) for row in item["tables"]["line_items"]]
        value = {name: Decimal(cell.value or 0) for name, cell in fields.items() if amount(cell)}
        # Gerçek tasarımların bir bölümü bazı toplamları basmaz.
        printed = {name for name, cell in fields.items() if cell.value is not None}
        assert sum(Decimal(row["line_total"].value or 0) for row in rows) == value["subtotal"]
        if {"tax_total", "total"} <= printed:
            assert value["subtotal"] + value["tax_total"] == value["total"]
        if "total" in printed:
            assert value["total"] - value["withholding_total"] == value["payable_total"]


def amount(cell: Cell) -> bool:
    return cell.value_type == "decimal"


# --- Puanlama ---


def found(cell: Cell) -> FieldValue:
    if cell.value is None:
        return FieldValue.missing("not_found")
    return FieldValue(value=cell.value)


def perfect(document: ExamDocument) -> Extraction:
    return Extraction(
        fields={name: found(cell) for name, cell in document.fields.items()},
        tables={"line_items": [{n: found(c) for n, c in row.items()} for row in document.rows]},
        reasons=[],
    )


def marks(document: ExamDocument, extraction: Extraction) -> tuple[bool, bool]:
    file = SourceFile(io.BytesIO(document.content), "image/png", bytes(32), document.pages)
    result = score(document, TextLayer().read(file), extraction, SCHEMA)
    return result["fields_exact"], result["exact"]


@needs_files
def test_one_mistake_fails_the_document() -> None:
    document = next(d for d in DOCUMENTS if d.fields["withholding_total"].value is None)
    answer = perfect(document)
    rows = answer.tables["line_items"]
    wrong = FieldValue(value="1.23")

    def field(name: str, value: FieldValue) -> Extraction:
        return answer.model_copy(update={"fields": {**answer.fields, name: value}})

    def table(rows: list[dict[str, FieldValue]]) -> Extraction:
        return answer.model_copy(update={"tables": {"line_items": rows}})

    assert marks(document, answer) == (True, True)
    assert marks(document, field("total", wrong)) == (False, False)
    assert marks(document, field("total", FieldValue.missing("not_found"))) == (False, False)
    assert marks(document, field("withholding_total", wrong)) == (False, False)  # uydurma
    assert marks(document, table([{**rows[0], "quantity": wrong}, *rows[1:]])) == (True, False)
    assert marks(document, table(rows[1:])) == (True, False)
    assert marks(document, table([*rows, rows[0]])) == (True, False)
