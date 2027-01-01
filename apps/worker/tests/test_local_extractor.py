"""Model servisi güvenilmeyen ve kesilebilen bir komşudur."""

from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import pytest
from docflow_contracts.layers import ExtractionInvalid, LayerUnavailable
from docflow_contracts.types import DocumentText, Page
from docflow_worker.layers.extraction.local import LocalExtractor

from .test_extraction import ANSWER, SCHEMA, read


class Model:
    """Verilen yanıtı döndüren ve soruları saklayan yerel sunucu."""

    def __init__(self) -> None:
        self.status = 200
        self.content = json.dumps(ANSWER)
        self.finish = "stop"
        self.asked: list[dict[str, Any]] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                model.asked.append(json.loads(self.rfile.read(size)))
                choice = {"message": {"content": model.content}, "finish_reason": model.finish}
                body = json.dumps({"choices": [choice]}).encode()
                self.send_response(model.status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None: ...

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def model() -> Iterator[Model]:
    fake = Model()
    Thread(target=fake.server.serve_forever, daemon=True).start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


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
