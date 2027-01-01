"""Kimlik, roller, CSRF, API anahtarı ve uç bazlı tenant izolasyonu (T06, T11).

Uçlar uygulamadan okunur. `CASES` içinde karşılığı olmayan yeni uç testi, dolayısıyla CI'ı kırar.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import httpx2
import psycopg
import pytest
import redis
from docflow_core.passwords import hash_password
from docflow_core.seed import ROLES, demo_id

from tests.samples.others import make_waybill

from .client import (
    KEY_BODY,
    PDF,
    SPEC,
    A,
    B,
    Client,
    assert_matches_contract,
    code,
    email,
    reset_limits,
)
from .conftest import Stack

pytestmark = pytest.mark.stack


@dataclass(frozen=True)
class Case:
    """`target`: yoldaki kimlik için verilen tenant'ta kayıt bulur veya oluşturur."""

    success: int
    body: Any = None
    target: Callable[[Client, str], str] | None = None
    ends_session: bool = False
    upload: bool = False


# Var olan değeri yeniden gönderir: revizyon açılmaz, belge öteki sınamalara aynı kalır.
SAME = {
    "action": "save",
    "expected_revision": 1,
    "changes": [{"path": "total", "value": None, "missing_reason": "extraction_failed"}],
}
WEBHOOK = {"url": "https://alici.invalid/", "subscribed_events": ["document.failed"]}


def schema_draft() -> dict[str, Any]:
    """Aynı ad ve sürüm ikinci kez eklenemez; sınama yinelenebilir olmalıdır."""
    field = {"name": "number", "type": "string", "required": True}
    return {
        "definition": {
            "name": f"sinama_{uuid4().hex}",
            "version": 1,
            "document_type": "waybill",
            "fields": [field],
            "tables": [],
            "rules": [],
        }
    }


def draft(client: Client, tenant: str) -> str:
    response = client.call("POST", "/v1/schemas", client.session(tenant), schema_draft())
    identifier: str = response.json()["id"]
    return identifier


def webhook(client: Client, tenant: str) -> str:
    """Çalışma alanı başına hedef sayısı sınırlıdır: önce eskiler silinir."""
    headers = client.session(tenant)
    for item in client.call("GET", "/v1/webhooks", headers).json()["items"]:
        client.call("DELETE", f"/v1/webhooks/{item['id']}", headers)
    identifier: str = client.call("POST", "/v1/webhooks", headers, WEBHOOK).json()["webhook"]["id"]
    return identifier


def failed(client: Client, tenant: str) -> str:
    """Yeniden denenince yine başarısız olur; deneme hakkı azalınca yenisi yüklenir."""
    return settled(client, tenant, PDF, lambda d: d["status"] == "failed", "failed")


def other_type(client: Client, tenant: str) -> str:
    """Türü doğrulanınca fatura olur; o zaman yenisi yüklenir."""
    content = make_waybill()[0]
    return settled(client, tenant, content, lambda d: d["document_type"] == "other", "other")


def settled(
    client: Client, tenant: str, content: bytes, fits: Callable[[Any], bool], kind: str
) -> str:
    """İşi bitmiş ve `fits` koşuluna uyan belge; uydukça yeniden kullanılır."""
    key = f"{kind} {tenant}"
    for _ in range(3):
        if key not in client.results:
            response = client.upload(client.session(tenant), content, tenant=tenant)
            client.results[key] = response.json()["document_id"]
        path = f"/v1/documents/{client.results[key]}"
        for _ in range(200):
            document = client.call("GET", path, client.session(tenant)).json()
            if document["status"] not in {"queued", "processing"}:
                break
            time.sleep(0.2)
        if fits(document) and document["latest_job"]["attempt"] < 8:
            return client.results[key]
        del client.results[key]
    raise AssertionError("belge istenen duruma gelmedi")


def invoice_schema(tenant: str) -> str:
    return str(demo_id(tenant, "schema", "invoice", "1"))


CASES = {
    ("POST", "/v1/auth/logout"): Case(204, ends_session=True),
    ("GET", "/v1/auth/me"): Case(200),
    ("GET", "/v1/api-keys"): Case(200),
    ("POST", "/v1/api-keys"): Case(201, body=KEY_BODY),
    ("DELETE", "/v1/api-keys/{api_key_id}"): Case(204, target=lambda c, t: c.api_key(t)[0]),
    ("GET", "/v1/documents"): Case(200),
    ("POST", "/v1/documents"): Case(202, upload=True),
    ("GET", "/v1/documents/{document_id}"): Case(200, target=lambda c, t: c.document(t)),
    ("DELETE", "/v1/documents/{document_id}"): Case(202, target=lambda c, t: c.document(t)),
    ("GET", "/v1/documents/{document_id}/result"): Case(200, target=lambda c, t: c.processed(t)),
    ("GET", "/v1/documents/{document_id}/pages/{page}"): Case(
        200, target=lambda c, t: c.processed(t)
    ),
    ("GET", "/v1/flows"): Case(200),
    ("GET", "/v1/flows/{flow_id}"): Case(200, target=lambda c, t: str(demo_id(t, "flow"))),
    ("POST", "/v1/flows"): Case(
        201, body=lambda: {"name": "Sınama", "active_schema_version_id": invoice_schema(A)}
    ),
    ("PATCH", "/v1/flows/{flow_id}"): Case(
        200, body={"name": "Alış faturaları"}, target=lambda c, t: str(demo_id(t, "flow"))
    ),
    ("GET", "/v1/schemas"): Case(200),
    ("POST", "/v1/schemas"): Case(201, body=schema_draft),
    ("POST", "/v1/schemas/{schema_version_id}/publish"): Case(200, target=draft),
    ("PATCH", "/v1/reviews/{document_id}"): Case(
        200, body=SAME, target=lambda c, t: c.processed(t)
    ),
    ("POST", "/v1/documents/{document_id}/retry"): Case(202, target=failed),
    ("POST", "/v1/reviews/{document_id}/confirm-type"): Case(
        202, body={"expected_revision": 1}, target=other_type
    ),
    ("GET", "/v1/reviews/{document_id}/changes"): Case(200, target=lambda c, t: c.processed(t)),
    ("GET", "/v1/tenant/settings"): Case(200),
    ("PUT", "/v1/tenant/settings"): Case(
        200, body={"tax_ids": ["1234567890"], "retention_days": 30}
    ),
    ("GET", "/v1/webhooks"): Case(200),
    ("POST", "/v1/webhooks"): Case(201, body=WEBHOOK),
    ("DELETE", "/v1/webhooks/{webhook_id}"): Case(204, target=webhook),
    ("GET", "/v1/webhooks/{webhook_id}/deliveries"): Case(200, target=webhook),
}
OPERATIONS = {
    (method.upper(), path): operation
    for path, item in SPEC["paths"].items()
    for method, operation in item.items()
    if (operation["x-sprint"] <= 1 or operation.get("x-ready")) and operation.get("security") != []
}
every_operation = pytest.mark.parametrize("key", OPERATIONS, ids=lambda k: f"{k[0]} {k[1]}")


def run(
    client: Client, key: tuple[str, str], headers: dict[str, str] | None, tenant: str = A
) -> httpx2.Response:
    method, template = key
    case = CASES[key]
    if case.upload:
        return client.upload(headers, tenant=tenant)
    target = "" if case.target is None else case.target(client, tenant)
    return client.call(method, fill(template, target), headers, body_of(case))


def body_of(case: Case) -> Any:
    return case.body() if callable(case.body) else case.body


def fill(template: str, identifier: str) -> str:
    return re.sub(r"\{\w+_id\}", identifier, template).replace("{page}", "1")


# --- Her uç için ---


def test_every_operation_has_a_case() -> None:
    """Uçların sözleşmeyle eşitliğini apps/api/tests/test_access.py denetler."""
    assert set(CASES) == set(OPERATIONS)
    for (_, path), case in CASES.items():
        assert ("{" in path) is (case.target is not None), path


@every_operation
def test_requires_credentials(client: Client, key: tuple[str, str]) -> None:
    for headers in (None, {"Cookie": "docflow_session=yok"}, {"X-API-Key": "dfk_yok.yok"}):
        assert code(run(client, key, headers)) == (401, "UNAUTHENTICATED")


@every_operation
@pytest.mark.parametrize("role", ROLES)
def test_role_matrix(client: Client, key: tuple[str, str], role: str) -> None:
    case, operation = CASES[key], OPERATIONS[key]
    headers = client.new_session(A, role) if case.ends_session else client.session(A, role)
    response = run(client, key, headers)
    if role in operation["x-roles"]:
        assert response.status_code == case.success, response.text
        assert_matches_contract(response, operation)
    else:
        assert code(response) == (403, "FORBIDDEN")


@every_operation
def test_session_writes_need_csrf_token(client: Client, key: tuple[str, str]) -> None:
    headers = client.session(A)
    others_token = client.session(B)["X-CSRF-Token"]
    for token in ({}, {"X-CSRF-Token": "yanlış".encode().hex()}, {"X-CSRF-Token": others_token}):
        response = run(client, key, {"Cookie": headers["Cookie"], **token})
        if key[0] == "GET":
            assert response.status_code == CASES[key].success
        else:
            assert code(response) == (403, "CSRF_FAILED")


@every_operation
def test_api_key_scope(client: Client, key: tuple[str, str]) -> None:
    scope = OPERATIONS[key]["x-scope"]
    every_scope = SPEC["components"]["schemas"]["ApiScope"]["enum"]
    _, everything = client.api_key(A, scopes=every_scope)
    if scope is None:
        assert code(run(client, key, everything)) == (401, "UNAUTHENTICATED")
        return
    _, only = client.api_key(A, scopes=[scope])
    assert run(client, key, only).status_code == CASES[key].success
    _, others = client.api_key(A, scopes=[s for s in every_scope if s != scope])
    assert code(run(client, key, others)) == (403, "FORBIDDEN")
    # Geçersiz anahtar, yanında geçerli oturum olsa da reddedilir.
    mixed = client.session(A) | {"X-API-Key": "dfk_yok.yok"}
    assert code(run(client, key, mixed)) == (401, "UNAUTHENTICATED")


@every_operation
def test_other_tenants_records_are_hidden(client: Client, key: tuple[str, str]) -> None:
    """T06: B'nin kaydı A'ya yok görünür; A'nın listesinde B'den iz yoktur."""
    credentials = [client.session(A)]
    if OPERATIONS[key]["x-scope"] is not None:
        credentials.append(client.api_key(A, scopes=[OPERATIONS[key]["x-scope"]])[1])
    if CASES[key].target is not None:
        for headers in credentials:
            assert code(run(client, key, headers, tenant=B)) == (404, "NOT_FOUND")
            assert run(client, key, headers, tenant=A).status_code == CASES[key].success
            random = client.call(key[0], fill(key[1], str(uuid4())), headers, body_of(CASES[key]))
            assert code(random) == (404, "NOT_FOUND")
    elif CASES[key].upload:
        for headers in credentials:
            assert code(client.upload(headers, tenant=B)) == (404, "NOT_FOUND")
    elif key[0] == "GET" and "items" in run(client, key, credentials[0]).json():
        client.api_key(B)
        webhook(client, A)
        webhook(client, B)
        client.document(A)
        client.document(B)
        seen = [
            {item["id"] for item in run(client, key, headers).json()["items"]}
            for headers in (*credentials, client.session(B))
        ]
        assert all(seen)
        for own in seen[:-1]:
            assert own.isdisjoint(seen[-1])


# --- Oturum ---


def test_login_cookie_and_session(client: Client) -> None:
    response = client.login(f"  {email(A, 'reviewer').upper()} ")
    assert response.status_code == 200
    assert_matches_contract(response, SPEC["paths"]["/v1/auth/login"]["post"])
    body = response.json()
    assert body["role"] == "reviewer"
    assert body["tenant"] == {"id": str(demo_id(A)), "name": A}
    cookie = response.headers["Set-Cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert response.headers["Cache-Control"] == "no-store"
    token = response.cookies["docflow_session"]
    assert token not in response.text
    me = client.call("GET", "/v1/auth/me", {"Cookie": f"docflow_session={token}"})
    assert me.json() == body


def test_failed_logins_look_the_same(client: Client) -> None:
    def outcome(response: httpx2.Response) -> tuple[int, dict[str, Any]]:
        return response.status_code, {k: v for k, v in response.json().items() if k != "request_id"}

    wrong = outcome(client.login(email(A, "viewer"), "yanlış"))
    assert wrong[0] == 401
    assert outcome(client.login("yok@demo-a.example", "yanlış")) == wrong
    assert outcome(client.login(email(A, "viewer"), tenant_id=str(demo_id(B)))) == wrong
    assert code(client.login("a\x00b@demo-a.example")) == (422, "VALIDATION_FAILED")


def test_logout_ends_only_that_session(client: Client) -> None:
    first, second = client.new_session(A, "viewer"), client.new_session(A, "viewer")
    response = client.call("POST", "/v1/auth/logout", first)
    assert response.status_code == 204
    assert "max-age=0" in response.headers["Set-Cookie"].lower()
    assert code(client.call("GET", "/v1/auth/me", first)) == (401, "UNAUTHENTICATED")
    assert client.call("GET", "/v1/auth/me", second).status_code == 200


@pytest.fixture
def user(admin: psycopg.Connection[Any]) -> Iterator[tuple[UUID, str]]:
    """İki tenant'ta farklı rolü olan geçici kullanıcı."""
    user_id, address = uuid4(), f"{uuid4()}@ortak.example"
    admin.execute(
        "INSERT INTO user_account (id, email, password_hash) VALUES (%s, %s, %s)",
        [user_id, address, hash_password("ortak-parola")],
    )
    for tenant, role in ((A, "admin"), (B, "viewer")):
        admin.execute(
            "INSERT INTO membership VALUES (%s, %s, %s)", [demo_id(tenant), user_id, role]
        )
    yield user_id, address
    admin.execute("UPDATE tenant SET status = 'active'")
    admin.execute("DELETE FROM membership WHERE user_id = %s", [user_id])
    admin.execute("DELETE FROM user_account WHERE id = %s", [user_id])


def test_member_of_two_tenants_must_choose(client: Client, user: tuple[UUID, str]) -> None:
    response = client.login(user[1], "ortak-parola")
    assert code(response) == (422, "VALIDATION_FAILED")
    assert [t["name"] for t in response.json()["details"]["tenants"]] == [A, B]
    assert code(client.login(user[1], "yanlış")) == (401, "UNAUTHENTICATED")
    for tenant, role in ((A, "admin"), (B, "viewer")):
        chosen = client.login(user[1], "ortak-parola", tenant_id=str(demo_id(tenant)))
        assert chosen.json()["role"] == role
        assert chosen.json()["tenant"]["name"] == tenant


def test_session_follows_membership_and_expiry(
    client: Client, admin: psycopg.Connection[Any], user: tuple[UUID, str]
) -> None:
    def login() -> dict[str, str]:
        response = client.login(user[1], "ortak-parola", tenant_id=str(demo_id(A)))
        return {"Cookie": f"docflow_session={response.cookies['docflow_session']}"}

    def status(headers: dict[str, str]) -> int:
        return client.call("GET", "/v1/api-keys", headers).status_code

    member = [demo_id(A), user[0]]
    headers = login()
    assert status(headers) == 200
    admin.execute(
        "UPDATE membership SET role = 'viewer' WHERE tenant_id = %s AND user_id = %s", member
    )
    assert status(headers) == 403
    admin.execute("DELETE FROM membership WHERE tenant_id = %s AND user_id = %s", member)
    assert status(headers) == 401

    admin.execute("INSERT INTO membership VALUES (%s, %s, 'admin')", member)
    headers = login()
    admin.execute("UPDATE session SET expires_at = now() WHERE user_id = %s", [user[0]])
    assert status(headers) == 401

    headers = login()
    assert status(headers) == 200
    admin.execute("UPDATE tenant SET status = 'suspended' WHERE id = %s", [demo_id(A)])
    assert status(headers) == 401


def test_repeated_failures_are_limited(client: Client, stack: Stack) -> None:
    reset_limits(stack)
    victim = email(B, "viewer")
    for _ in range(10):
        assert client.login(victim, "yanlış").status_code == 401
    # Sınır dolunca doğru parola da denenmez.
    response = client.login(victim)
    assert code(response) == (429, "RATE_LIMITED")
    assert 0 < int(response.headers["Retry-After"]) <= 900
    assert client.login(email(A, "viewer")).status_code == 200
    reset_limits(stack)
    assert client.login(victim).status_code == 200


# --- API anahtarı ---


def test_revoked_key_stops_working(client: Client) -> None:
    """T11."""
    key_id, headers = client.api_key(A)
    assert client.call("GET", "/v1/flows", headers).status_code == 200
    for _ in range(2):
        revoked = client.call("DELETE", f"/v1/api-keys/{key_id}", client.session(A))
        assert revoked.status_code == 204
    assert code(client.call("GET", "/v1/flows", headers)) == (401, "UNAUTHENTICATED")


def test_key_expiry_and_suspension(client: Client, admin: psycopg.Connection[Any]) -> None:
    key_id, headers = client.api_key(A, expires_at="2099-01-01T00:00:00Z")
    assert client.call("GET", "/v1/flows", headers).status_code == 200
    admin.execute("UPDATE tenant SET status = 'suspended' WHERE id = %s", [demo_id(A)])
    try:
        assert client.call("GET", "/v1/flows", headers).status_code == 401
    finally:
        admin.execute("UPDATE tenant SET status = 'active'")
    admin.execute("UPDATE api_key SET expires_at = now() WHERE id = %s", [key_id])
    assert client.call("GET", "/v1/flows", headers).status_code == 401


def test_key_secret_is_shown_once(client: Client, admin: psycopg.Connection[Any]) -> None:
    key_id, headers = client.api_key(A)
    secret = headers["X-API-Key"]
    client.call("GET", "/v1/flows", headers)
    listed = client.call("GET", "/v1/api-keys", client.session(A))
    assert secret not in listed.text
    item = next(i for i in listed.json()["items"] if i["id"] == key_id)
    assert secret.startswith(item["prefix"])
    assert item["last_used_at"] is not None
    row = admin.execute("SELECT k::text FROM api_key k WHERE id = %s", [key_id]).fetchone()
    assert row is not None
    assert secret not in row[0]
    # Ön ek tek başına veya başka gizli değerle geçmez.
    assert client.call("GET", "/v1/flows", {"X-API-Key": secret[:-1]}).status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"scopes": []},
        {"scopes": ["flows:read", "flows:read"]},
        {"scopes": ["admin"]},
        {"name": ""},
        {"name": "a\x00b"},
        {"expires_at": "2020-01-01T00:00:00Z"},
        {"expires_at": "2099-01-01T00:00:00"},
        {"tenant_id": str(uuid4())},
    ],
)
def test_invalid_key_request(client: Client, change: dict[str, Any]) -> None:
    response = client.call("POST", "/v1/api-keys", client.session(A), KEY_BODY | change)
    assert code(response) == (422, "VALIDATION_FAILED")


def test_pagination_visits_every_row_once(client: Client) -> None:
    for _ in range(5):
        client.api_key(B)
    headers = client.session(B)
    everything = client.call("GET", "/v1/api-keys?limit=100", headers).json()
    assert everything["next_cursor"] is None
    seen, cursor = [], ""
    while True:
        page = client.call("GET", f"/v1/api-keys?limit=2{cursor}", headers).json()
        seen += page["items"]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert seen == everything["items"]
    for query in ("cursor=x", "cursor=W10=", "cursor=MQ==", "limit=0", "limit=101"):
        response = client.call("GET", f"/v1/api-keys?{query}", headers)
        assert code(response) == (422, "VALIDATION_FAILED"), query


# --- Kayıt ve loglar ---


def test_audit_trail(client: Client, admin: psycopg.Connection[Any]) -> None:
    key_id, _ = client.api_key(A)
    client.call("DELETE", f"/v1/api-keys/{key_id}", client.session(A))
    rows = admin.execute(
        "SELECT action, tenant_id, actor_type, actor_id FROM audit_event"
        " WHERE object_id = %s ORDER BY created_at",
        [key_id],
    ).fetchall()
    owner = (demo_id(A), "user", demo_id(A, "owner"))
    assert rows == [("api_key.created", *owner), ("api_key.revoked", *owner)]


def test_logs_have_no_credentials(client: Client, stack: Stack) -> None:
    headers = client.new_session(A, "owner")
    _, key = client.api_key(A)
    client.call("GET", "/v1/flows", key)
    client.login(email(A, "owner"), "yanlis-parola-123")
    time.sleep(1)
    logs = stack.compose("logs", "api", "migrate")
    assert "giriş reddedildi" in logs
    for secret in (
        headers["Cookie"].partition("=")[2],
        headers["X-CSRF-Token"],
        key["X-API-Key"],
        stack.values["DOCFLOW_DEMO_PASSWORD"],
        "yanlis-parola-123",
        email(A, "owner"),
    ):
        assert secret not in logs


def test_auth_functions_belong_to_restricted_role(admin: psycopg.Connection[Any]) -> None:
    rows = admin.execute(
        "SELECT p.proname, o.rolname, o.rolcanlogin, o.rolbypassrls, p.prosecdef,"
        "  has_function_privilege('docflow_app', p.oid, 'EXECUTE'),"
        "  has_function_privilege('docflow_dispatcher', p.oid, 'EXECUTE')"
        " FROM pg_proc p JOIN pg_roles o ON o.oid = p.proowner"
        " WHERE p.pronamespace = 'public'::regnamespace AND p.proname LIKE 'auth\\_%'"
    ).fetchall()
    names = {"auth_user", "auth_tenants", "auth_session", "auth_api_key"}
    assert {row[0] for row in rows} == names
    for row in rows:
        assert row[1:] == ("docflow_auth", False, False, True, True, False), row[0]
    writable = admin.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
        " AND relkind = 'r' AND (has_any_column_privilege('docflow_auth', oid, 'INSERT, UPDATE')"
        " OR has_table_privilege('docflow_auth', oid, 'DELETE, TRUNCATE'))"
    ).fetchall()
    assert writable == []
    schema = admin.execute("SELECT has_schema_privilege('docflow_auth', 'public', 'CREATE')")
    assert schema.fetchone() == (False,)


# --- İstek sınırı ---


def test_tenant_cannot_starve_the_others(client: Client, stack: Stack) -> None:
    """Sayaç sınıra getirilir; 1200 istek atılmaz."""
    mine, theirs = client.session(A), client.session(B)

    def fill(minute: int) -> None:
        with redis.Redis.from_url(stack.settings.queue_url.get_secret_value()) as valkey:
            valkey.set(f"docflow:requests:{demo_id(A)}:{minute}", 1200, ex=120)

    now = int(time.time()) // 60
    fill(now)
    fill(now + 1)
    try:
        response = client.call("GET", "/v1/flows", mine)
        assert code(response) == (429, "RATE_LIMITED")
        assert 0 < int(response.headers["Retry-After"]) <= 60
        assert client.call("GET", "/v1/flows", theirs).status_code == 200
    finally:
        with redis.Redis.from_url(stack.settings.queue_url.get_secret_value()) as valkey:
            valkey.delete(*(f"docflow:requests:{demo_id(A)}:{m}" for m in (now, now + 1)))
    assert client.call("GET", "/v1/flows", mine).status_code == 200
