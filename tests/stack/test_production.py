"""Sunucu kurulumu (compose.production.yaml): HTTPS, yönlendirme ve demo verisinin yokluğu."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
from collections.abc import Iterator
from uuid import uuid4

import httpx2
import pytest

from .client import PDF
from .conftest import PROJECT, Stack, eventually, free_port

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
        # Gerçek kurulumda başka sağlayıcıdaki S3 deposudur; testte ayrı bir klasör.
        self.values["DOCFLOW_BACKUP_REPOSITORY"] = "/backup/repository"
        self.values["DOCFLOW_BACKUP_PASSWORD"] = secrets.token_hex(24)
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


def restic(server: Production, *arguments: str) -> str:
    return server.compose(
        *("run", "--rm", "--no-deps", "--entrypoint", "restic", "backup", *arguments)
    )


def test_backup_returns_to_a_new_server_without_deleted_documents(
    server: Production, browser: httpx2.Client, csrf: dict[str, str]
) -> None:
    flow = browser.get("/v1/flows").json()["items"][0]["id"]

    def upload() -> str:
        response = browser.post(
            "/v1/documents",
            headers=csrf | {"Idempotency-Key": str(uuid4())},
            files={"file": ("gizli-unvan.pdf", PDF, "application/pdf")},
            data={"flow_id": flow},
        )
        return str(response.json()["document_id"])

    def status(document: str) -> int:
        return browser.get(f"/v1/documents/{document}").status_code

    def stored() -> str:
        return server.compose(
            *("run", "--rm", "--no-deps", "--entrypoint", "bash", "backup", "-c"),
            "RCLONE_CONFIG_STORE_TYPE=s3 rclone lsf --recursive --files-only store:docflow",
        )

    kept, deleted = upload(), upload()
    server.compose("build", "backup")
    server.compose("run", "--rm", "--no-deps", "backup", "once")
    later = upload()
    assert browser.delete(f"/v1/documents/{deleted}", headers=csrf).is_success
    server.compose("up", "--detach", "--no-deps", "cleaner")
    eventually(lambda: f"{deleted}/original" not in stored())
    server.compose("run", "--rm", "--no-deps", "backup", "ledger")

    # Sunucu kayboldu: veritabanı ve depo birimleri yok, yalnızca yedek ve .env duruyor.
    server.compose("rm", "--stop", "--force")
    volumes = [f"{server.project}_{name}-data" for name in ("postgres", "seaweedfs", "valkey")]
    subprocess.run(["docker", "volume", "rm", *volumes], check=True, capture_output=True)  # noqa: S603, S607
    server.up("postgres", "seaweedfs", "valkey")
    server.compose("up", "--no-deps", "db-roles", "storage-init")
    server.compose("run", "--rm", "--no-deps", "backup", "restore")
    command = ("python", "-m", "docflow_worker.cleaner", "--after-restore")
    server.compose("run", "--rm", "--no-deps", "cleaner", *command)
    server.up("proxy")

    assert status(kept) == 401  # yedekteki oturumlar geçersizdir
    login = browser.post("/v1/auth/login", json={"email": OWNER, "password": PASSWORD})
    assert login.status_code == 200, login.text
    assert [status(d) for d in (kept, deleted, later)] == [200, 410, 404]
    assert f"{kept}/original" in stored()
    # RLS ve roller de döndü: uygulama rolü bağlam olmadan hiçbir belgeyi görmez.
    query = "set role docflow_app; select count(*) from document"
    psql = ("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "docflow", "-qAtc", query)
    assert server.compose(*psql).strip() == "0"


def test_backup_writes_to_an_s3_repository(server: Production) -> None:
    target = (
        *("-e", "RESTIC_REPOSITORY=s3:http://seaweedfs:8333/yedek"),
        *("-e", f"AWS_ACCESS_KEY_ID={server.values['S3_ACCESS_KEY']}"),
        *("-e", f"AWS_SECRET_ACCESS_KEY={server.values['S3_SECRET_KEY']}"),
    )
    mkdir = "RCLONE_CONFIG_STORE_TYPE=s3 rclone mkdir store:yedek"  # sağlayıcıda elle açılır
    server.compose("run", "--rm", "--no-deps", "--entrypoint", "bash", "backup", "-c", mkdir)
    server.compose("run", "--rm", "--no-deps", *target, "backup", "once")
    assert "1 snapshots" in server.compose("run", "--rm", "--no-deps", *target, "backup", "list")


def test_backup_is_encrypted_and_wrong_password_opens_nothing(server: Production) -> None:
    search = "grep -rl gizli-unvan /backup/repository | wc -l; ls /backup"
    shell = ("run", "--rm", "--no-deps", "--entrypoint", "bash", "backup", "-c", search)
    count, *names = server.compose(*shell).split()
    assert count == "0"
    assert "work" not in names  # geçici kopya silindi
    assert "2 snapshots" in restic(server, "snapshots")
    wrong = ("run", "--rm", "--no-deps", "-e", "RESTIC_PASSWORD=yanlis", "backup", "once")
    with pytest.raises(AssertionError, match="parola"):
        server.compose(*wrong)
