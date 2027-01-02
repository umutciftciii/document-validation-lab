"""Webhook isteği: nereye gider, nereye gitmez, ne zaman kesilir."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml
from docflow_worker import webhook_http
from docflow_worker.webhook_delivery import (
    MAX_ATTEMPTS,
    Delivery,
    delay_seconds,
    outcome,
    payload,
    signature,
)
from docflow_worker.webhook_http import Result, post
from jsonschema import Draft202012Validator, FormatChecker

from tests.certificates import write_certificate

OWN = frozenset({"alici.test"})
URL = "https://alici.test:8443/olay?k=1"


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("sertifika")
    write_certificate(path, "alici.test")
    return path


@pytest.fixture
def context(folder: Path) -> ssl.SSLContext:
    return ssl.create_default_context(cafile=str(folder / "cert.pem"))


@contextmanager
def server(
    folder: Path, monkeypatch: pytest.MonkeyPatch, answer: Callable[[Any], None], tls: bool = True
) -> Iterator[list[bytes]]:
    """Gelen ilk okumayı saklar, `answer` ile yanıtlar. 8443 ve ad yerel sunucuya yönlendirilir."""
    received: list[bytes] = []
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(folder / "cert.pem", folder / "key.pem")

    def serve() -> None:
        try:
            connection, _ = listener.accept()
            if tls:
                connection = server_context.wrap_socket(connection, server_side=True)
            with connection:
                data = connection.recv(65536)
                while tls and not data.endswith(b"\r\n\r\n{}"):
                    data += connection.recv(65536)
                received.append(data)
                answer(connection)
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    connect = socket.create_connection
    monkeypatch.setattr(webhook_http, "resolve", lambda host, _: ["127.0.0.1"])
    monkeypatch.setattr(
        socket,
        "create_connection",
        lambda address, limit: connect((address[0], port), limit),
    )
    try:
        yield received
    finally:
        listener.close()
        thread.join(5)


def reply(text: str) -> Callable[[Any], None]:
    return lambda stream: stream.sendall(text.encode())


@pytest.mark.parametrize("status", [200, 204, 302, 404, 500])
def test_status_is_returned_without_following(
    folder: Path, context: ssl.SSLContext, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    answer = reply(f"HTTP/1.1 {status} X\r\nLocation: https://127.0.0.1/\r\n\r\n")
    with server(folder, monkeypatch, answer) as received:
        result = post(URL, b"{}", {"X-A": "1"}, private_hosts=OWN, context=context)
    assert result == Result(status=status)
    head = received[0].decode().split("\r\n")
    assert head[0] == "POST /olay?k=1 HTTP/1.1"
    assert {"Host: alici.test:8443", "X-A: 1", "Content-Length: 2"} <= set(head)


def test_internal_address_is_never_contacted(
    folder: Path, context: ssl.SSLContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    with server(folder, monkeypatch, reply("")) as received:
        assert post(URL, b"{}", {}, context=context) == Result(error="address_not_allowed")
        # Adreslerden biri bile içerideyse hiçbirine gidilmez.
        monkeypatch.setattr(webhook_http, "resolve", lambda *_: ["8.8.8.8", "10.0.0.1"])
        assert post(URL, b"{}", {}, context=context) == Result(error="address_not_allowed")
    assert received == []


def test_checked_address_is_the_one_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ad bir kez çözülür; bağlantı o adrese kurulur (DNS yeniden bağlama)."""
    used: list[str] = []

    def connect(address: tuple[str, int], limit: float) -> None:
        used.append(address[0])
        raise ConnectionRefusedError

    monkeypatch.setattr(webhook_http, "resolve", lambda *_: ["8.8.8.8", "8.8.4.4"])
    monkeypatch.setattr(socket, "create_connection", connect)
    assert post(URL, b"{}", {}) == Result(error="connection_failed")
    assert used == ["8.8.8.8", "8.8.4.4"]


def test_untrusted_certificate_is_refused(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with server(folder, monkeypatch, reply("HTTP/1.1 200 X\r\n\r\n")) as received:
        result = post(URL, b"{}", {}, private_hosts=OWN)
    assert result == Result(error="connection_failed")
    assert received == []


def drip(stream: Any) -> None:
    stream.sendall(b"HTTP/1.1 200 X\r\n")
    while True:
        stream.sendall(b"X-A: 1\r\n")
        time.sleep(0.1)


@pytest.mark.parametrize(
    ("answer", "tls"),
    [(lambda _: time.sleep(3), True), (drip, True), (lambda _: time.sleep(3), False)],
    ids=["sessiz", "damla damla", "el sıkışmada sessiz"],
)
def test_slow_server_is_cut(
    folder: Path,
    context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[Any], None],
    tls: bool,
) -> None:
    with server(folder, monkeypatch, answer, tls):
        started = time.monotonic()
        result = post(URL, b"{}", {}, private_hosts=OWN, context=context, deadline=0.5)
        assert time.monotonic() - started < 2
    assert result == Result(error="timeout")


@pytest.mark.parametrize("host", ["yok.invalid", "a" * 70 + ".example"])
def test_unknown_host(host: str) -> None:
    assert post(f"https://{host}/", b"{}", {}) == Result(error="connection_failed")


@pytest.mark.parametrize(
    ("result", "attempt", "expected"),
    [
        (Result(200), 1, "delivered"),
        (Result(204), MAX_ATTEMPTS, "delivered"),
        (Result(302), 1, "dead"),
        (Result(400), 1, "dead"),
        (Result(410), 1, "dead"),
        (Result(429), 1, "failed"),
        (Result(503), 4, "failed"),
        (Result(503), MAX_ATTEMPTS, "dead"),
        (Result(error="timeout"), 1, "failed"),
        (Result(error="connection_failed"), MAX_ATTEMPTS, "dead"),
        (Result(error="address_not_allowed"), 1, "dead"),
    ],
)
def test_outcome(result: Result, attempt: int, expected: str) -> None:
    assert outcome(result, attempt) == expected


def test_waiting_grows() -> None:
    for attempt, minutes in ((1, 1), (2, 5), (3, 25), (4, 125)):
        assert 0.8 * minutes <= delay_seconds(attempt) / 60 <= 1.2 * minutes


def test_payload_and_signature_match_contract() -> None:
    spec = yaml.safe_load(
        (Path(__file__).parents[3] / "packages/contracts/openapi.yaml").read_text(encoding="utf-8")
    )
    delivery = Delivery(
        id=uuid4(),
        tenant_id=uuid4(),
        endpoint_id=uuid4(),
        event_id=uuid4(),
        attempt=1,
        url=URL,
        secret_ciphertext=b"",
        previous_secret_ciphertext=None,
        type="document.needs_review",
        created_at=datetime(2027, 1, 1, tzinfo=UTC),
        flow_id=uuid4(),
        document_id=uuid4(),
        job_id=uuid4(),
    )
    body = payload(delivery, "https://api.example/")
    assert payload(delivery, "https://api.example/") == body
    schema = {
        **spec["components"]["schemas"]["WebhookPayload"],
        "components": spec["components"],
    }
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(body))
    assert json.loads(body)["result_url"] == (
        f"https://api.example/v1/documents/{delivery.document_id}/result"
    )
    headers = signature(body, ["whsec_x"], 1700000000)
    expected = hmac.new(b"whsec_x", b"1700000000." + body, hashlib.sha256).hexdigest()
    assert headers == {
        "X-DocFlow-Timestamp": "1700000000",
        "X-DocFlow-Signature": f"v1={expected}",
    }
    both = signature(body, ["whsec_y", "whsec_x"], 1700000000)["X-DocFlow-Signature"]
    assert both.split(",")[1] == f"v1={expected}"
    (header,) = (
        parameter
        for parameter in spec["webhooks"]["documentEvent"]["post"]["parameters"]
        if parameter["name"] == "X-DocFlow-Signature"
    )
    for value in (headers["X-DocFlow-Signature"], both):
        assert re.fullmatch(header["schema"]["pattern"], value)
