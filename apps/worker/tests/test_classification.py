"""Tür, sözcüğün geçmesinden değil belgenin ne olduğundan anlaşılır; çelişkide karar verilmez."""

from __future__ import annotations

import json

import pytest
from docflow_contracts.layers import LayerUnavailable
from docflow_contracts.types import DocumentText, Page, Word
from docflow_worker.layers.classification.local import LocalClassifier, agreed
from docflow_worker.layers.classification.title import named, title_type

from .conftest import Model

type Row = tuple[float, float, str]  # üst, yükseklik, yazı; " | " geniş boşluktur


def read(*rows: Row, blank: int = 0) -> DocumentText:
    words = []
    for top, height, text in rows:
        for index, piece in enumerate(text.split(" | ")):
            left = 0.05 + 0.25 * index
            for word in piece.split():
                right = left + 0.01 * len(word)
                words.append(Word(text=word, bbox=(left, top, right, top + height)))
                left = right + 0.004
    empty = [Page(number=n + 1, source="ocr", words=[]) for n in range(blank)]
    return DocumentText(pages=[*empty, Page(number=blank + 1, source="text_layer", words=words)])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("FATURA", "invoice"),
        ("SATIŞ FATURASI", "invoice"),
        ("e-Fatura", "invoice"),
        ("Hizmet Faturasi", "invoice"),  # OCR "ı" yerine "i" okur
        ("FATURA / INVOICE", "invoice"),
        ("FATURA SURETİ", "invoice"),
        ("PROFORMA FATURA", "other"),
        ("SEVK İRSALİYESİ", "other"),
        ("e-İrsaliye", "other"),
        ("Statement of Account", "other"),
        ("Fatura No", None),
        ("Fatura: ABC", None),
        ("2026 FATURASI", None),
        ("Geciken fatura ödemeleri", None),
        ("Hayâl Ambalaj A.Ş.", None),
        ("Bu belge için ayrıca düzenlenecek olan fatura", None),
        ("", None),
    ],
)
def test_only_a_document_name_is_a_title(text: str, expected: str | None) -> None:
    assert named(text) == expected


def test_title_is_found_beside_other_text() -> None:
    text = read(
        (0.05, 0.015, "Hayâl Ambalaj A.Ş. | | SEVK İRSALİYESİ"), (0.1, 0.01, "Fatura No: 7")
    )
    assert title_type(text) == "other"


def test_column_heading_is_not_a_title() -> None:
    assert title_type(read((0.3, 0.01, "Tarih | Fatura | Borç | Bakiye"))) is None


def test_larger_title_wins_and_equal_ones_decide_nothing() -> None:
    label = (0.2, 0.01, "Sevk İrsaliyesi")
    assert title_type(read((0.05, 0.02, "FATURA"), label)) == "invoice"
    assert title_type(read((0.05, 0.01, "FATURA"), label)) is None


def test_first_page_with_text_is_read() -> None:
    assert title_type(read((0.05, 0.02, "FATURA"), blank=1)) == "invoice"
    assert title_type(DocumentText(pages=[Page(number=1, source="ocr", words=[])])) is None


@pytest.mark.parametrize(
    ("title", "model", "expected"),
    [
        ("invoice", "invoice", "invoice"),
        ("other", "other", "other"),
        (None, "invoice", "invoice"),
        (None, "other", "other"),
        ("invoice", "other", None),
        ("other", "invoice", None),
        ("invoice", None, None),
        (None, None, None),
    ],
)
def test_contradiction_is_left_to_a_person(
    title: str | None, model: str | None, expected: str | None
) -> None:
    assert agreed(title, model) == expected


LETTER = read((0.05, 0.01, "Konu: Geciken ödemeler"), (0.1, 0.01, "Faturanız ektedir | 7"))


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"document_type": "invoice"}, "invoice"),
        ({"document_type": "letter"}, "other"),
        ({"document_type": "proforma invoice"}, "invoice"),  # belgede "proforma" yazmıyor
        ({"document_type": "packing slip"}, "other"),  # listede yok, yine de fatura değil
        ({"document_type": "tax invoice"}, None),
        ({"document_type": None}, None),
        ({"document_type": ["invoice"]}, None),
        ({}, None),
        ([], None),
    ],
)
def test_model_answer_is_not_trusted(model: Model, answer: object, expected: str | None) -> None:
    model.content = json.dumps(answer)
    assert LocalClassifier(model.url).classify(LETTER).document_type == expected


def test_proforma_must_be_printed(model: Model) -> None:
    model.content = json.dumps({"document_type": "proforma invoice"})
    text = read((0.05, 0.01, "Banka için PRO FORMA olarak verilmiştir"))
    assert LocalClassifier(model.url).classify(text).document_type == "other"


def test_model_reads_the_page_line_by_line(model: Model) -> None:
    LocalClassifier(model.url).classify(LETTER)
    asked = model.asked[0]["messages"][0]["content"][0]["text"]
    assert asked == "Konu: Geciken ödemeler\nFaturanız ektedir    7"


def test_document_without_text_is_not_asked(model: Model) -> None:
    empty = DocumentText(pages=[Page(number=1, source="ocr", words=[])])
    assert LocalClassifier(model.url).classify(empty).document_type is None
    assert model.asked == []


def test_service_that_is_down_is_retried_later(model: Model) -> None:
    model.status = 503
    with pytest.raises(LayerUnavailable):
        LocalClassifier(model.url).classify(LETTER)
