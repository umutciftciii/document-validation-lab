"""Mock cevapları sentetik setle aynı mı, katmanlardan geçince kayıpsız mı?"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest
from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentSchema
from docflow_worker.layers.classification.mock import MockClassifier
from docflow_worker.layers.extraction.mock import MockExtractor
from docflow_worker.layers.ocr.mock import MockOcr
from docflow_worker.layers.validation.basic import BasicValidator

from .generate import MIME, Sample, generate
from .mock_data import ANSWERS, PAGES, build, dump
from .others import make_waybill

SCHEMA = DocumentSchema.model_validate(
    json.loads(
        (
            Path(__file__).resolve().parents[2] / "packages/contracts/schemas/invoice.v1.json"
        ).read_text(encoding="utf-8")
    )
)


def test_files_are_current() -> None:
    """Hata verirse: uv run python -m tests.samples.mock_data"""
    pages, answers = build()
    assert PAGES.read_text(encoding="utf-8") == dump(pages)
    assert ANSWERS.read_text(encoding="utf-8") == dump(answers)


def source(content: bytes, mime_type: str, pages: int) -> SourceFile:
    return SourceFile(io.BytesIO(content), mime_type, hashlib.sha256(content).digest(), pages)


@pytest.mark.parametrize("sample", list(generate()), ids=lambda s: s.name)
def test_layers_return_the_known_answer(sample: Sample) -> None:
    text = MockOcr().read(source(sample.content, MIME[sample.format], sample.pages))
    assert len(text.pages) == sample.pages
    assert MockClassifier().classify(text).document_type == "invoice"
    result = BasicValidator().validate(MockExtractor().extract(text, SCHEMA), SCHEMA)
    assert result.fields.keys() == sample.fields.keys()
    for name, cell in sample.fields.items():
        field = result.fields[name].field
        assert (field.value, field.missing_reason) == (cell.value, cell.missing_reason)
        if field.value is not None:
            assert field.evidence is not None
            assert field.evidence.page == cell.page
    assert [{n: c.field.value for n, c in row.items()} for row in result.tables["line_items"]] == [
        {n: c.value for n, c in row.items()} for row in sample.rows
    ]
    # Mock çıkarıcının sonucu gerçek sanılmasın.
    assert "MOCK_EXTRACTOR" in result.reasons
    missing = "REQUIRED_FIELD_MISSING" in sample.expected()["reasons"]
    assert ("REQUIRED_FIELD_MISSING" in result.reasons) is missing


def test_waybill_is_not_an_invoice() -> None:
    content, _ = make_waybill()
    text = MockOcr().read(source(content, "application/pdf", 1))
    assert MockClassifier().classify(text).document_type == "other"
