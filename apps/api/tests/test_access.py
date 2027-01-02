"""Kodlanan uçlar ve yetkileri sözleşmeyle birebir mi? Veritabanı gerekmez."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml
from docflow_api.access import Access, ApiScope, Role
from docflow_api.main import create_app
from docflow_api.tenant import TenantSettings
from docflow_core.settings import ApiSettings
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

SPEC: dict[str, Any] = yaml.safe_load(
    (Path(__file__).parents[3] / "packages/contracts/openapi.yaml").read_text(encoding="utf-8")
)
CURRENT_SPRINT = 1
PROBES = {("GET", "/healthz"), ("GET", "/readyz")}
APP = create_app(
    ApiSettings(
        database_url=SecretStr("postgresql://app@127.0.0.1:1/x"),
        queue_url=SecretStr("redis://127.0.0.1:1/0"),
        s3_endpoint_url="http://127.0.0.1:1",
        s3_access_key=SecretStr("a"),
        s3_secret_key=SecretStr("b"),
        s3_bucket="x",
        webhook_key=SecretStr("k" * 32),
        totp_key=SecretStr("t" * 32),
        web_key=SecretStr("w" * 32),
    )
)


def implemented() -> dict[tuple[str, str], Access | None]:
    found = {}
    for context in iter_route_contexts(APP.routes):
        route = context.original_route
        assert isinstance(route, APIRoute), route
        rules = [d.call for d in route.dependant.dependencies if isinstance(d.call, Access)]
        assert len(rules) <= 1, route.path
        for method in route.methods or ():
            found[(method, route.path)] = rules[0] if rules else None
    return {key: rule for key, rule in found.items() if key not in PROBES}


def test_routes_and_access_rules_match_contract() -> None:
    expected = {
        (method.upper(), path): None
        if operation.get("security") == []
        else Access(operation["x-scope"], frozenset(operation["x-roles"]))
        for path, item in SPEC["paths"].items()
        for method, operation in item.items()
        if operation["x-sprint"] <= CURRENT_SPRINT or operation.get("x-ready")
    }
    assert implemented() == expected


def test_enums_match_contract() -> None:
    schemas = SPEC["components"]["schemas"]
    assert list(get_args(Role.__value__)) == schemas["Role"]["enum"]
    assert list(get_args(ApiScope.__value__)) == schemas["ApiScope"]["enum"]


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ('{"email": "a@b.example", "password": "gizli", "x": 1}', "application/json"),
        ('{"email": "a@b.example", "password": ["gizli"]}', "application/json"),
        ('{"password": "gizli"', "application/json"),
        # Başka siteden form gönderimiyle oturum açılamaz.
        ('{"email": "a@b.example", "password": "gizli"}', "text/plain"),
    ],
)
def test_invalid_login_does_not_echo_input(body: str, content_type: str) -> None:
    response = TestClient(APP).post(
        "/v1/auth/login", content=body, headers={"Content-Type": content_type}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_FAILED"
    assert "gizli" not in response.text


def test_login_is_refused_without_rate_limiter() -> None:
    response = TestClient(APP).post(
        "/v1/auth/login", json={"email": "a@b.example", "password": "x"}
    )
    assert (response.status_code, response.json()["code"]) == (503, "SERVICE_UNAVAILABLE")


def test_unknown_path_uses_error_schema() -> None:
    response = TestClient(APP).get("/v1/yok")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
    assert response.json()["request_id"] == response.headers["X-Request-Id"]


def test_access_log_has_route_template(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        TestClient(APP).get("/v1/flows/1234")
    record = next(r for r in caplog.records if r.name == "docflow_api.access")
    assert vars(record)["route"] == "/v1/flows/{flow_id}"


def test_unexpected_error_hides_details() -> None:
    app = create_app(
        ApiSettings(
            database_url=SecretStr("postgresql://app@127.0.0.1:1/x"),
            queue_url=SecretStr("redis://127.0.0.1:1/0"),
            s3_endpoint_url="http://127.0.0.1:1",
            s3_access_key=SecretStr("a"),
            s3_secret_key=SecretStr("b"),
            s3_bucket="x",
            webhook_key=SecretStr("k" * 32),
            totp_key=SecretStr("t" * 32),
            web_key=SecretStr("w" * 32),
        )
    )

    @app.get("/bozuk")
    def broken() -> None:
        raise ZeroDivisionError("gizli")

    response = TestClient(app, raise_server_exceptions=False).get("/bozuk")
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL_ERROR")
    assert response.json()["request_id"] == response.headers["X-Request-Id"] != ""
    assert "gizli" not in response.text


@pytest.mark.parametrize(
    ("numbers", "valid"),
    [
        ([], True),
        (["1234567890", "10000000146", "DE123456789"], True),
        (["1234567891"], False),  # denetim hanesi tutmuyor
        (["1234567890", "1234567890"], False),
        (["123 456 78 90"], False),
        (["1234"], False),
        ([f"DE{n:09}" for n in range(21)], False),
    ],
)
def test_own_tax_ids(numbers: list[str], valid: bool) -> None:
    if valid:
        assert TenantSettings(tax_ids=numbers, retention_days=30).tax_ids == numbers
    else:
        with pytest.raises(ValidationError):
            TenantSettings(tax_ids=numbers, retention_days=30)


def test_uploaded_file_is_never_served() -> None:
    """Zararlı dosya stratejisi buna dayanır (TEC-74): API yalnızca JSON ve önizleme verir.

    Dosyanın kendisini veren bir uç eklenecekse önce zararlı dosya taraması gerekir.
    """
    kinds = {
        kind
        for path in SPEC["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict)
        for response in operation.get("responses", {}).values()
        for kind in response.get("content", {})
    }
    assert kinds == {"application/json", "image/png"}
