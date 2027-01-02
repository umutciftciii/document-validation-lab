from __future__ import annotations

import logging

import pytest
from docflow_api import main
from docflow_core.settings import ApiSettings
from fastapi.testclient import TestClient
from pydantic import SecretStr

SETTINGS = ApiSettings(
    database_url=SecretStr("postgresql://app:gizli@127.0.0.1:1/x"),
    queue_url=SecretStr("redis://:gizli@127.0.0.1:1/0"),
    s3_endpoint_url="http://127.0.0.1:1",
    s3_access_key=SecretStr("a"),
    s3_secret_key=SecretStr("b"),
    s3_bucket="x",
    webhook_key=SecretStr("k" * 32),
    totp_key=SecretStr("t" * 32),
    web_key=SecretStr("w" * 32),
)
CHECKS = {
    "postgres": "check_postgres",
    "queue": "check_queue",
    "object_storage": "check_object_storage",
}


def client_with_down(monkeypatch: pytest.MonkeyPatch, down: set[str]) -> TestClient:
    def fail(settings: ApiSettings) -> None:
        raise ConnectionError(settings.database_url.get_secret_value())

    for name, function in CHECKS.items():
        monkeypatch.setattr(main, function, fail if name in down else lambda settings: None)
    return TestClient(main.create_app(SETTINGS))


@pytest.mark.parametrize(
    ("down", "code", "status"),
    [
        (set(), 200, "ok"),
        ({"queue"}, 200, "degraded"),
        ({"postgres"}, 503, "unavailable"),
        ({"object_storage"}, 503, "unavailable"),
        ({"postgres", "queue", "object_storage"}, 503, "unavailable"),
    ],
)
def test_readiness(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    down: set[str],
    code: int,
    status: str,
) -> None:
    client = client_with_down(monkeypatch, down)
    response = client.get("/readyz")
    assert response.status_code == code
    assert response.json() == {
        "status": status,
        "checks": {name: "unavailable" if name in down else "ok" for name in CHECKS},
    }
    assert client.get("/healthz").status_code == 200
    assert "gizli" not in caplog.text


def test_checks_fail_without_services() -> None:
    response = TestClient(main.create_app(SETTINGS)).get("/readyz")
    assert response.status_code == 503
    assert set(response.json()["checks"].values()) == {"unavailable"}


def test_access_log_has_no_query_string(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = client_with_down(monkeypatch, set())
    with caplog.at_level(logging.INFO):
        response = client.get("/yok/ayse?token=gizli")
    record = next(r for r in caplog.records if r.name == "docflow_api.access")
    fields = vars(record)
    assert fields["status"] == 404
    assert fields["request_id"] == response.headers["X-Request-Id"]
    assert "gizli" not in str(fields)
    assert "ayse" not in str(fields)
