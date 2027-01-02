"""Sunucu kurulumu (compose.production.yaml): HTTPS, yönlendirme ve demo verisinin yokluğu."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from uuid import uuid4

import httpx2
import pytest

from .client import PDF
from .conftest import PROJECT, Stack, free_port

pytestmark = pytest.mark.stack
OWNER = "sahip@ornek.example"
PASSWORD = "uzun-bir-deneme-parolasi"  # noqa: S105


class Production(Stack):
    project = f"{PROJECT}-uretim"

    def __init__(self) -> None:
        super().__init__()
        del self.values["DOCFLOW_DEMO_PASSWORD"], self.values["DOCFLOW_TRUSTED_PROXIES"]
        ports = {name: str(free_port()) for name in ("HTTP_PORT", "HTTPS_PORT")}
        self.values |= ports | {"DOCFLOW_DOMAIN": "localhost", "DOCFLOW_TLS": "internal"}
        files = os.environ.get("COMPOSE_FILE", "compose.yaml")
        self.values["COMPOSE_FILE"] = f"{files}:compose.production.yaml"


@pytest.fixture(scope="module")
def server() -> Iterator[Production]:
    server = Production()
    server.compose("down", "--volumes")
    try:
        # Belge işleme öteki testlerdedir; burada yalnızca dışarıya açılan yol kurulur.
        server.up("--build", "proxy")
        yield server
    finally:
        server.compose("down", "--volumes")


@pytest.fixture(scope="module")
def browser(server: Production) -> Iterator[httpx2.Client]:
    # Sertifikayı deneme için Caddy'nin kendisi imzalar.
    base = f"https://localhost:{server.values['HTTPS_PORT']}"
    with httpx2.Client(base_url=base, verify=False, timeout=15, trust_env=False) as http:
        yield http


@pytest.fixture(scope="module")
def csrf(server: Production, browser: httpx2.Client) -> dict[str, str]:
    """Kurulum kılavuzundaki ilk adım: çalışma alanı aç, parolayı bağlantıyla koy, gir."""
    output = server.compose(
        *("run", "--rm", "--no-deps", "migrate", "python", "-m", "docflow_core.admin"),
        *("create-workspace", "Örnek A.Ş.", OWNER, "/contracts/invoice.v1.json"),
    )
    found = re.search(r"/parola#(\S+)", output)
    assert found, output
    body = {"token": found[1], "password": PASSWORD}
    assert browser.post("/v1/auth/password-reset/accept", json=body).is_success
    login = browser.post("/v1/auth/login", json={"email": OWNER, "password": PASSWORD})
    assert login.status_code == 200, login.text
    cookie = login.headers["set-cookie"].lower()
    assert "secure" in cookie
    assert "httponly" in cookie
    return {"X-CSRF-Token": login.json()["csrf_token"]}


def test_only_the_proxy_is_published(server: Production) -> None:
    config = json.loads(server.compose("config", "--format", "json"))
    services = config["services"]
    assert [name for name, service in services.items() if service.get("ports")] == ["proxy"]
    reachable = set(services["proxy"]["networks"])
    closed = ("postgres", "valkey", "seaweedfs", "model", "worker", "monitor")
    assert not [name for name in closed if reachable & set(services[name]["networks"])]
    assert all(service["logging"]["options"]["max-size"] for service in services.values())


def test_http_goes_to_https(server: Production, browser: httpx2.Client) -> None:
    answer = httpx2.get(f"http://localhost:{server.values['HTTP_PORT']}/giris", trust_env=False)
    assert answer.status_code == 308
    assert answer.headers["location"].startswith("https://")
    page = browser.get("/giris")
    assert page.status_code == 200
    assert "max-age=31536000" in page.headers["strict-transport-security"]
    assert "server" not in page.headers


def test_inner_endpoints_are_not_reachable(browser: httpx2.Client) -> None:
    key = {"X-API-Key": "x"}
    for path in ("/readyz", "/metrics", "/docs", "/openapi.json"):
        for headers in ({}, key):
            assert browser.get(path, headers=headers).status_code == 404, path


def test_there_are_no_demo_users(server: Production, csrf: dict[str, str]) -> None:
    query = "select string_agg(email, ',') from user_account"
    command = ("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "docflow", "-Atc", query)
    assert server.compose(*command).strip() == OWNER


def test_document_is_uploaded_with_session_and_with_api_key(
    browser: httpx2.Client, csrf: dict[str, str]
) -> None:
    flow = browser.get("/v1/flows").json()["items"][0]["id"]

    def upload(http: httpx2.Client, headers: dict[str, str]) -> int:
        return http.post(
            "/v1/documents",
            headers=headers | {"Idempotency-Key": str(uuid4())},
            files={"file": ("fatura.pdf", PDF, "application/pdf")},
            data={"flow_id": flow},
        ).status_code

    assert upload(browser, csrf) == 202
    body = {"name": "test", "scopes": ["documents:write"]}
    key = browser.post("/v1/api-keys", headers=csrf, json=body).json()["secret"]
    with httpx2.Client(base_url=browser.base_url, verify=False, trust_env=False) as program:
        assert upload(program, {"X-API-Key": key}) == 202
        assert upload(program, {"X-API-Key": "yanlis"}) == 401


def test_login_limit_sees_the_real_client(server: Production, browser: httpx2.Client) -> None:
    """İstemcinin yazdığı adres geçmez; sayaç bağlanan adrese yazılır."""
    forged = {"X-Forwarded-For": "203.0.113.9", "X-API-Key": "x"}
    body = {"email": "yok@ornek.example", "password": "yanlis-parola-yanlis"}
    assert browser.post("/v1/auth/login", json=body, headers=forged).status_code == 401
    command = 'REDISCLI_AUTH="$VALKEY_PASSWORD" valkey-cli --scan --pattern "*:address:*"'
    keys = server.compose("exec", "-T", "valkey", "sh", "-c", command).split()
    forged_key = f"docflow:login:address:{hashlib.sha256(b'203.0.113.9').hexdigest()}"
    assert len(keys) == 1
    assert keys != [forged_key]
