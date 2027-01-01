"""Model servisi güvenilmeyen ve kesilebilen bir komşudur."""

from __future__ import annotations

import json

import pytest
from docflow_contracts.layers import ExtractionInvalid, LayerUnavailable
from docflow_contracts.types import DocumentText, Page
from docflow_worker.layers.extraction.local import LocalExtractor

from .conftest import Model
from .test_extraction import ANSWER, SCHEMA, read


@pytest.fixture(autouse=True)
def extraction_answer(model: Model) -> None:
    model.content = json.dumps(ANSWER)


def test_answer_is_tied_to_the_document(model: Model) -> None:
    result = LocalExtractor(model.url).extract(read(), SCHEMA)
    assert result.fields["total"].value == "20960.90"
    assert result.reasons == []
    asked = model.asked[0]
    assert "20.960,90 TL" in asked["messages"][0]["content"][0]["text"]
    template = json.loads(asked["chat_template_kwargs"]["template"])
    assert {field.name for field in SCHEMA.fields} < set(template)
    assert asked["temperature"] == 0


def test_neighbour_values_do_not_reach_the_result(model: Model) -> None:
    model.content = json.dumps(ANSWER | {"order_number": "SIP-1", "beklenmeyen": "x"})
    result = LocalExtractor(model.url).extract(read(), SCHEMA)
    assert set(result.fields) == {field.name for field in SCHEMA.fields}


def test_empty_document_is_not_asked(model: Model) -> None:
    text = DocumentText(pages=[Page(number=1, source="ocr", words=[])])
    result = LocalExtractor(model.url).extract(text, SCHEMA)
    assert all(value.value is None for value in result.fields.values())
    assert model.asked == []


@pytest.mark.parametrize(
    ("content", "finish"), [("{", "stop"), ("[]", "stop"), (json.dumps(ANSWER), "length")]
)
def test_broken_or_cut_answer_is_refused(model: Model, content: str, finish: str) -> None:
    model.content, model.finish = content, finish
    with pytest.raises(ExtractionInvalid):
        LocalExtractor(model.url).extract(read(), SCHEMA)


@pytest.mark.parametrize(
    ("status", "error"),
    [(400, ExtractionInvalid), (500, LayerUnavailable), (503, LayerUnavailable)],
)
def test_service_errors(model: Model, status: int, error: type[Exception]) -> None:
    model.status = status
    with pytest.raises(error):
        LocalExtractor(model.url).extract(read(), SCHEMA)


def test_service_that_is_down_is_retried_later(model: Model) -> None:
    model.server.server_close()
    with pytest.raises(LayerUnavailable):
        LocalExtractor(model.url, seconds=1).extract(read(), SCHEMA)
