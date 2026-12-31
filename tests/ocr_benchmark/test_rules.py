"""Çıkarıcının ve puanlamanın kendisi doğru mu? OCR motoru gerektirmez."""

from __future__ import annotations

import hashlib
import io

import pytest
from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentSchema, DocumentText, FieldValue, Word
from docflow_worker.layers.extraction.reading import split_label

from tests.samples.generate import MIME, Sample, generate
from tests.samples.layouts import BLIND, LAYOUTS, Cell

from .engines import TextLayer
from .rules import COLUMNS, LABELS, RuleExtractor, fold
from .run import SCHEMA
from .score import match_rows, outcome, score

SAMPLES = list(generate())
DIGITAL = [sample for sample in SAMPLES if sample.quality is None]


def schema() -> DocumentSchema:
    return DocumentSchema.model_validate_json(SCHEMA.read_text(encoding="utf-8"))


def read(sample: Sample) -> DocumentText:
    digest = hashlib.sha256(sample.content).digest()
    file = SourceFile(io.BytesIO(sample.content), MIME[sample.format], digest, sample.pages)
    return TextLayer().read(file)


@pytest.mark.parametrize(
    "sample", [s for s in DIGITAL if s.layout not in BLIND], ids=lambda sample: sample.name
)
def test_perfect_text_gives_the_answer_key(sample: Sample) -> None:
    """Metin hatasızken kalan hata kuralındır; ayar setinde kural hatası yoktur."""
    text = read(sample)
    result = score(sample, text, RuleExtractor().extract(text, schema()), schema())
    assert result["read"]["read"] == result["read"]["expected"]
    assert {n for n, c in result["cells"].items() if set(c) - {"dogru", "bos"}} == set()
    assert result["rows"]["found"] == len(sample.rows)
    assert result["valid"]
    assert result["without_evidence"] == 0


def test_blind_labels_are_not_in_the_rules() -> None:
    """Kör görünümlerin ayar setinde geçmeyen etiketleri kurallara sızmaz."""
    labels = {name: {fold(v) for v in layout.labels.values()} for name, layout in LAYOUTS.items()}
    tuning = set().union(*(labels[name] for name in labels.keys() - BLIND))
    blind = set().union(*(labels[name] for name in BLIND)) - tuning
    rules = {fold(text) for texts in (LABELS | COLUMNS).values() for text in texts}
    assert blind
    assert not blind & rules


def test_scans_have_no_text_layer() -> None:
    for sample in SAMPLES:
        assert read(sample).is_empty == (sample.quality is not None)


@pytest.mark.parametrize(
    ("expected", "found", "result"),
    [
        ("100.50", "100.5", "dogru"),
        ("100.50", "100.05", "yanlis"),
        ("100.50", None, "eksik"),
        (None, "1", "uydurma"),
        (None, None, "bos"),
    ],
)
def test_outcomes(expected: str | None, found: str | None, result: str) -> None:
    got = FieldValue(value=found) if found else FieldValue.missing("not_found")
    assert outcome(Cell(expected, "decimal"), got) == result


def test_turkish_letters_matter_but_case_does_not() -> None:
    cell = Cell("İskonto Işık", "string")
    assert outcome(cell, FieldValue(value="iskonto ışık")) == "dogru"
    assert outcome(cell, FieldValue(value="iskonto isik")) == "yanlis"


def test_rows_keep_their_order() -> None:
    expected = [{"line_total": Cell(v, "decimal")} for v in ("1.00", "2.00", "2.00", "3.00")]
    found = [{"line_total": FieldValue(value=v)} for v in ("2.00", "9.00", "3.00", "1.00")]
    assert match_rows(expected, found) == [(1, 0), (3, 2)]


def test_label_glued_to_its_value_is_split() -> None:
    parts = split_label(Word(text="VKN:1234", bbox=(0.1, 0.1, 0.9, 0.2)))
    assert [(part.text, part.bbox) for part in parts] == [
        ("VKN:", (0.1, 0.1, 0.5, 0.2)),
        ("1234", (0.5, 0.1, 0.9, 0.2)),
    ]
    assert len(split_label(Word(text="No:", bbox=(0, 0, 1, 1)))) == 1
