"""Ağ gerektirmeyen sahte model servisi."""

from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import pytest


class Model:
    """Verilen yanıtı döndüren ve soruları saklayan yerel sunucu."""

    def __init__(self) -> None:
        self.status = 200
        self.content = "{}"
        self.finish = "stop"
        self.asked: list[dict[str, Any]] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                model.asked.append(json.loads(self.rfile.read(size)))
                choice = {"message": {"content": model.content}, "finish_reason": model.finish}
                plain = {"content": model.content, "stop_type": {"stop": "eos"}.get(model.finish)}
                shaped = plain if self.path == "/completion" else {"choices": [choice]}
                body = json.dumps(shaped).encode()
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
