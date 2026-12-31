from __future__ import annotations

import json
import logging
import sys

import pytest
from docflow_core.logs import JsonFormatter


def render(message: str, *args: object, **extra: object) -> str:
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "INFO", "msg": message, "args": args, **extra}
    )
    return JsonFormatter("test").format(record)


@pytest.mark.parametrize(
    "secret",
    [
        "Bearer abc.def-123",
        "postgresql://docflow_app:gizli-parola@postgres:5432/docflow",
        "redis://:gizli-parola@valkey:6379/0",
        "password=gizli-parola",
        "ayse@example.com",
        "TR33 0006 1005 1978 6457 8413 26",
        "TR330006100519786457841326",
        "1234567890",
        "12345678901",
    ],
)
def test_masks_sensitive_values_in_text(secret: str) -> None:
    for output in (render("değer: %s", secret), render("x", nested={"list": [secret]})):
        assert "***" in output
        assert "gizli-parola" not in output
        assert secret not in output


@pytest.mark.parametrize(
    "key", ["password", "X-API-Key", "Authorization", "Set-Cookie", "value", "excerpt", "tax_id"]
)
def test_masks_sensitive_keys(key: str) -> None:
    assert json.loads(render("x", payload={key: "ABC Ltd"}))["payload"][key] == "***"


def test_keeps_ordinary_fields() -> None:
    entry = json.loads(
        render("iş %s", "bitti", job_id="0b8f3c52-95e4-4f0e-9d6e-1c5a7c3b2a10", attempt=2)
    )
    assert entry["message"] == "iş bitti"
    assert entry["job_id"] == "0b8f3c52-95e4-4f0e-9d6e-1c5a7c3b2a10"
    assert entry["attempt"] == 2
    assert entry["service"] == "test"


def test_exception_message_is_not_logged() -> None:
    try:
        raise ValueError("Fatura sahibi: Ayşe Yılmaz")
    except ValueError:
        output = render("hata", exc_info=sys.exc_info())
    entry = json.loads(output)
    assert entry["exception"]["type"] == "builtins.ValueError"
    assert "test_logs.py" in entry["exception"]["frames"][-1]
    assert "Ayşe" not in output
