"""Kimlik, roller, CSRF, API anahtarı ve uç bazlı tenant izolasyonu (T06, T11).

Uçlar uygulamadan okunur. `CASES` içinde karşılığı olmayan yeni uç testi, dolayısıyla CI'ı kırar.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx2
import psycopg
import pytest
import redis
from docflow_api.second_factor import STEP_SECONDS, code_at
from docflow_core.admin import create_workspace, reset_password, reset_totp
from docflow_core.db import tenant_transaction
from docflow_core.passwords import hash_password
from docflow_core.seed import ROLES, demo_id

from tests.samples.generate import generate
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


@pytest.fixture(autouse=True)
def fresh_minute(stack: Stack) -> None:
    """Hızlı makinede bu dosya dakikalık istek sınırını aşar; her sınama sıfırdan sayar."""
    with redis.Redis.from_url(stack.settings.queue_url.get_secret_value()) as valkey:
        for key in valkey.scan_iter("docflow:requests:*"):
            valkey.delete(key)


@dataclass(frozen=True)
class Case:
    """`target`: yoldaki kimlik için verilen tenant'ta kayıt bulur veya oluşturur.

    Yolda iki kimlik varsa `/` ile ayrılır. `body_for`: verilen tenant'ın kaydını isteyen gövde.
    """

    success: int
    body: Any = None
    target: Callable[[Client, str], str] | None = None
    body_for: Callable[[Client, str], Any] | None = None
    ends_session: bool = False
    # İstekten önce aynı oturumla yapılacaklar; isteğin başlıklarını ve gövdesini döner.
    prepare: Callable[[Client, dict[str, str]], tuple[dict[str, str], Any]] | None = None
    upload: bool = False


# Var olan değeri yeniden gönderir: revizyon açılmaz, belge öteki sınamalara aynı kalır.
SAME = {
    "action": "save",
    "expected_revision": 1,
    "changes": [{"path": "total", "value": None, "missing_reason": "extraction_failed"}],
}
WEBHOOK = {"url": "https://alici.invalid/", "subscribed_events": ["document.failed"]}


# Örnek, okunmuş metni olan belgeden yapılır.
TEACHABLE = next(generate()).content
PASSWORD = "uzun-bir-parola"  # noqa: S105
OTHER = "baska-bir-parola"


def new_email() -> str:
    return f"{uuid4()}@davet.example"


def invite(
    client: Client, tenant: str, address: str = "", role: str = "viewer", by: str = "owner"
) -> Any:
    """Bekleyen davet sayısı sınırlıdır; sınamaların bıraktıkları önce silinir."""
    headers = client.session(tenant)
    pending = client.call("GET", "/v1/invitations?limit=100", headers).json()["items"]
    for item in pending if len(pending) > 30 else []:
        client.call("DELETE", f"/v1/invitations/{item['id']}", headers)
    body = {"email": address or new_email(), "role": role}
    response = client.call("POST", "/v1/invitations", client.session(tenant, by), body)
    assert response.status_code == 201, response.text
    return response.json()


def accept(client: Client, token: str, password: str = PASSWORD) -> httpx2.Response:
    body = {"token": token, "password": password}
    return client.call("POST", "/v1/auth/invitation/accept", body=body)


def enroll(client: Client, tenant: str, role: str) -> str:
    """Davetle katılan üyenin e-postası."""
    created = invite(client, tenant, role=role)
    response = accept(client, created["token"])
    assert response.status_code == 204, response.text
    address: str = created["invitation"]["email"]
    return address


def headers_of(response: httpx2.Response) -> dict[str, str]:
    """Oturum açan yanıttaki çerez ve CSRF belirteci."""
    assert response.status_code == 200, response.text
    return {
        "Cookie": f"docflow_session={response.cookies['docflow_session']}",
        "X-CSRF-Token": response.json()["csrf_token"],
    }


def join(client: Client, tenant: str, role: str) -> tuple[str, dict[str, str]]:
    """Davetle katılan üyenin e-postası ve oturumu."""
    reset_limits(client.stack)
    address = enroll(client, tenant, role)
    login = client.login(address, PASSWORD)
    assert login.json()["role"] == role
    return address, headers_of(login)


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


def teachable(client: Client, tenant: str) -> dict[str, str]:
    """Onaylanmış ama örnek olmayan belge; önceki sınamanın örneği kaldırılır."""
    headers = client.session(tenant)
    document = settled(
        client,
        tenant,
        TEACHABLE,
        lambda d: d["status"] in {"needs_review", "approved"},
        "teachable",
    )
    path = f"/v1/documents/{document}"
    if client.call("GET", path, headers).json()["status"] == "needs_review":
        body = {"action": "approve", "expected_revision": 1}
        response = client.call("PATCH", f"/v1/reviews/{document}", headers, body)
        assert response.status_code == 200, response.text
    examples = f"/v1/schemas/{invoice_schema(tenant)}/examples"
    for item in client.call("GET", f"{examples}?limit=100", headers).json()["items"]:
        if item["document_id"] == document:
            client.call("DELETE", f"{examples}/{item['id']}", headers)
    return {"document_id": document}


def example(client: Client, tenant: str) -> str:
    """Örneğin şeması ve kendisi: `şema/örnek`."""
    schema = invoice_schema(tenant)
    path, body = f"/v1/schemas/{schema}/examples", teachable(client, tenant)
    response = client.call("POST", path, client.session(tenant), body)
    assert response.status_code == 201, response.text
    return f"{schema}/{response.json()['id']}"


def member(client: Client, tenant: str, role: str = "viewer") -> str:
    """Davetle katılan yeni üye; kimliği döner."""
    address = enroll(client, tenant, role)
    items = client.call("GET", "/v1/members?limit=100", client.session(tenant)).json()["items"]
    return next(str(item["id"]) for item in items if item["email"] == address)


def invited(client: Client, tenant: str) -> str:
    identifier: str = invite(client, tenant)["invitation"]["id"]
    return identifier


def start_totp(client: Client, headers: dict[str, str]) -> str:
    response = client.call("POST", "/v1/auth/totp", headers, {"password": PASSWORD})
    assert response.status_code == 201, response.text
    secret: str = response.json()["secret"]
    return secret


def totp(secret: str, ahead: int = 0) -> str:
    return code_at(secret, int(time.time()) // STEP_SECONDS + ahead)


def enable_totp(client: Client, headers: dict[str, str]) -> tuple[dict[str, str], str, list[str]]:
    """Yeni oturum, gizli değer ve kurtarma kodları."""
    secret = start_totp(client, headers)
    body = {"code": totp(secret)}
    response = client.call("POST", "/v1/auth/totp/confirm", headers, body)
    assert response.status_code == 200, response.text
    return headers_of_enabled(response), secret, response.json()["recovery_codes"]


def headers_of_enabled(response: httpx2.Response) -> dict[str, str]:
    return {
        "Cookie": f"docflow_session={response.cookies['docflow_session']}",
        "X-CSRF-Token": response.json()["session"]["csrf_token"],
    }


def ready_to_confirm(client: Client, headers: dict[str, str]) -> tuple[dict[str, str], Any]:
    return headers, {"code": totp(start_totp(client, headers))}


def ready_to_disable(client: Client, headers: dict[str, str]) -> tuple[dict[str, str], Any]:
    fresh, _, recovery = enable_totp(client, headers)
    return fresh, {"password": PASSWORD, "code": recovery[0]}


CASES = {
    ("GET", "/v1/auth/totp"): Case(200),
    ("POST", "/v1/auth/totp"): Case(201, body={"password": PASSWORD}, ends_session=True),
    ("POST", "/v1/auth/totp/confirm"): Case(
        200, body={"code": "000000"}, ends_session=True, prepare=ready_to_confirm
    ),
    ("POST", "/v1/auth/totp/disable"): Case(
        204,
        body={"password": PASSWORD, "code": "000000"},
        ends_session=True,
        prepare=ready_to_disable,
    ),
    ("DELETE", "/v1/members/{user_id}/totp"): Case(204, target=member),
    ("GET", "/v1/members"): Case(200),
    ("PATCH", "/v1/members/{user_id}"): Case(200, body={"role": "reviewer"}, target=member),
    ("DELETE", "/v1/members/{user_id}"): Case(204, target=member),
    ("GET", "/v1/invitations"): Case(200),
    ("POST", "/v1/invitations"): Case(201, body=lambda: {"email": new_email(), "role": "viewer"}),
    ("DELETE", "/v1/invitations/{invitation_id}"): Case(204, target=invited),
    ("DELETE", "/v1/members/{user_id}/sessions"): Case(204, target=member),
    ("POST", "/v1/members/{user_id}/password-reset"): Case(201, target=member),
    ("POST", "/v1/auth/logout"): Case(204, ends_session=True),
    ("POST", "/v1/auth/logout-all"): Case(204, ends_session=True),
    ("POST", "/v1/auth/password"): Case(
        200, body={"current_password": PASSWORD, "new_password": OTHER}, ends_session=True
    ),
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
    ("GET", "/v1/schemas/{schema_version_id}/examples"): Case(
        200, target=lambda _, t: invoice_schema(t)
    ),
    ("POST", "/v1/schemas/{schema_version_id}/examples"): Case(
        201, target=lambda _, t: invoice_schema(t), body_for=teachable
    ),
    ("DELETE", "/v1/schemas/{schema_version_id}/examples/{example_id}"): Case(204, target=example),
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
    ("POST", "/v1/webhooks/{webhook_id}/secret"): Case(
        201, target=webhook, body={"keep_previous": True}
    ),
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
    return client.call(method, fill(template, target), headers, body_of(case, client, tenant))


def body_of(case: Case, client: Client, tenant: str) -> Any:
    if case.body_for is not None:
        return case.body_for(client, tenant)
    return case.body() if callable(case.body) else case.body


def fill(template: str, identifier: str) -> str:
    for part in identifier.split("/"):
        template = re.sub(r"\{\w+_id\}", part, template, count=1)
    return template.replace("{page}", "1")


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
    headers = join(client, A, role)[1] if case.ends_session else client.session(A, role)
    if case.prepare is None:
        response = run(client, key, headers)
    else:
        response = client.call(*key, *case.prepare(client, headers))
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
            nowhere = fill(key[1], f"{uuid4()}/{uuid4()}")
            random = client.call(key[0], nowhere, headers, body_of(CASES[key], client, A))
            assert code(random) == (404, "NOT_FOUND")
    elif CASES[key].upload:
        for headers in credentials:
            assert code(client.upload(headers, tenant=B)) == (404, "NOT_FOUND")
    elif key[0] == "GET" and "items" in run(client, key, credentials[0]).json():
        client.api_key(B)
        webhook(client, A)
        webhook(client, B)
        invited(client, A)
        invited(client, B)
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


# --- Üyeler ve davetler ---


def me(client: Client, headers: dict[str, str]) -> httpx2.Response:
    return client.call("GET", "/v1/auth/me", headers)


def user_id(client: Client, headers: dict[str, str]) -> str:
    identifier: str = me(client, headers).json()["user"]["id"]
    return identifier


def test_invitation_is_described_and_used_once(client: Client) -> None:
    address = new_email()
    created = invite(client, A, f" {address.upper()} ", "reviewer")
    assert created["invitation"]["email"] == address
    listed = client.call("GET", "/v1/invitations", client.session(A))
    assert created["token"] not in listed.text
    token = {"token": created["token"]}
    path = "/v1/auth/invitation"
    described = client.call("POST", path, body=token)
    assert described.json() == {"email": address, "role": "reviewer", "tenant_name": A}
    assert_matches_contract(described, SPEC["paths"][path]["post"])
    assert client.login(address, PASSWORD).status_code == 401
    assert accept(client, created["token"]).status_code == 204
    assert client.login(address, PASSWORD).json()["role"] == "reviewer"
    assert code(accept(client, created["token"])) == (404, "NOT_FOUND")
    assert code(client.call("POST", path, body=token)) == (404, "NOT_FOUND")
    response = client.call(
        "POST", "/v1/invitations", client.session(A), {"email": address, "role": "viewer"}
    )
    assert code(response) == (409, "INVALID_STATE")


def test_unusable_invitations(client: Client, admin: psycopg.Connection[Any]) -> None:
    def refused(created: Any) -> bool:
        return code(accept(client, created["token"])) == (404, "NOT_FOUND")

    assert code(accept(client, "yok")) == (404, "NOT_FOUND")
    first = invite(client, A)
    second = invite(client, A, first["invitation"]["email"])
    assert refused(first)  # yenisi yerine geçti
    client.call("DELETE", f"/v1/invitations/{second['invitation']['id']}", client.session(A))
    assert refused(second)

    expired = invite(client, A)
    admin.execute(
        "UPDATE invitation SET expires_at = now() WHERE id = %s", [expired["invitation"]["id"]]
    )
    assert refused(expired)
    listed = client.call("GET", "/v1/invitations?limit=100", client.session(A)).json()["items"]
    assert expired["invitation"]["id"] not in {item["id"] for item in listed}

    for password in ("kisa", "x" * 11):
        waiting = invite(client, A)
        assert code(accept(client, waiting["token"], password)) == (422, "VALIDATION_FAILED")
    address = waiting["invitation"]["email"]
    assert code(accept(client, waiting["token"], address)) == (422, "VALIDATION_FAILED")
    assert accept(client, waiting["token"]).status_code == 204


def test_existing_account_joins_with_its_own_password(client: Client, stack: Stack) -> None:
    """Davet, başka çalışma alanındaki hesabın parolasını değiştiremez."""
    reset_limits(stack)
    address = enroll(client, B, "viewer")
    created = invite(client, A, address, "reviewer")
    assert code(accept(client, created["token"], "baska-bir-parola")) == (401, "UNAUTHENTICATED")
    assert client.login(address, PASSWORD).json()["tenant"]["name"] == B
    assert accept(client, created["token"]).status_code == 204
    chosen = client.login(address, PASSWORD, tenant_id=str(demo_id(A)))
    assert chosen.json()["role"] == "reviewer"


def test_simultaneous_accepts_create_one_member(client: Client) -> None:
    created = invite(client, A)
    body = {"token": created["token"], "password": PASSWORD}
    url = f"http://127.0.0.1:{client.stack.values['API_PORT']}/v1/auth/invitation/accept"
    with ThreadPoolExecutor(4) as workers:
        codes = list(
            workers.map(
                lambda _: httpx2.post(url, json=body, timeout=15, trust_env=False).status_code,
                range(4),
            )
        )
    # Geç kalan, hesabı açılmış bulursa parolasıyla doğrulanır; yine de ikinci üyelik oluşmaz.
    assert sorted(codes) == [204, 404, 404, 404]
    items = client.call("GET", "/v1/members?limit=100", client.session(A)).json()["items"]
    assert [i["email"] for i in items].count(created["invitation"]["email"]) == 1


def test_admin_cannot_touch_ownership(client: Client) -> None:
    admin_headers, owner = client.session(A, "admin"), str(demo_id(A, "owner"))
    viewer = member(client, A)
    for method, path, body in (
        ("POST", "/v1/invitations", {"email": new_email(), "role": "owner"}),
        ("PATCH", f"/v1/members/{viewer}", {"role": "owner"}),
        ("PATCH", f"/v1/members/{owner}", {"role": "viewer"}),
        ("DELETE", f"/v1/members/{owner}", None),
    ):
        assert code(client.call(method, path, admin_headers, body)) == (403, "FORBIDDEN"), path


def test_last_owner_stays(client: Client) -> None:
    owner, path = client.session(B), f"/v1/members/{demo_id(B, 'owner')}"
    for method, body in (("PATCH", {"role": "admin"}), ("DELETE", None)):
        assert code(client.call(method, path, owner, body)) == (409, "INVALID_STATE")
    assert me(client, owner).json()["role"] == "owner"
    # İkinci sahip varken ilki ayrılabilir.
    _, first = join(client, B, "owner")
    response = client.call("DELETE", f"/v1/members/{user_id(client, first)}", owner)
    assert response.status_code == 204
    assert code(me(client, first)) == (401, "UNAUTHENTICATED")


def test_lost_rights_end_sessions_and_invitations(client: Client) -> None:
    """Çıkarılan veya yetkisi düşen yönetici, önceden verdiği bağlantıyla geri dönemez."""
    for action in ("DELETE", "PATCH"):
        _, manager = join(client, A, "admin")
        body = {"email": new_email(), "role": "admin"}
        created = client.call("POST", "/v1/invitations", manager, body).json()
        path = f"/v1/members/{user_id(client, manager)}"
        change = {"role": "viewer"} if action == "PATCH" else None
        assert client.call(action, path, client.session(A), change).status_code < 300
        assert me(client, manager).status_code == (401 if action == "DELETE" else 200)
        assert client.call("GET", "/v1/members", manager).status_code in {401, 403}
        assert code(accept(client, created["token"])) == (404, "NOT_FOUND")


def test_app_role_opens_accounts_only_for_invited(client: Client, stack: Stack) -> None:
    """Hesap açma yetkisi, bağlamdaki çalışma alanının davet ettiği e-postayla sınırlıdır."""
    address = invite(client, A)["invitation"]["email"]
    url = stack.database_url("docflow_app", "DOCFLOW_APP_PASSWORD")
    insert = "INSERT INTO user_account (id, email) VALUES (gen_random_uuid(), %s)"
    with psycopg.connect(url, autocommit=True) as connection:
        for tenant, target in ((A, new_email()), (B, address)):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                tenant_transaction(connection, demo_id(tenant)),
            ):
                connection.execute(insert, [target])
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT token_hash FROM invitation")


def test_member_changes_are_audited(client: Client, admin: psycopg.Connection[Any]) -> None:
    address, headers = join(client, A, "viewer")
    target = user_id(client, headers)
    client.call("PATCH", f"/v1/members/{target}", client.session(A), {"role": "reviewer"})
    client.call("DELETE", f"/v1/members/{target}", client.session(A))
    rows = admin.execute(
        "SELECT action, actor_id::text, metadata FROM audit_event WHERE object_id = %s"
        " AND object_type = 'user' ORDER BY created_at",
        [target],
    ).fetchall()
    owner = str(demo_id(A, "owner"))
    assert rows == [
        ("member.joined", target, {"role": "viewer"}),
        ("member.role_changed", owner, {"from": "viewer", "to": "reviewer"}),
        ("member.removed", owner, {"role": "reviewer"}),
    ]
    found = admin.execute(
        "SELECT FROM audit_event WHERE metadata::text LIKE %s", [f"%{address}%"]
    ).fetchone()
    assert found is None


# --- Parola ---


def change(client: Client, headers: dict[str, str], current: str, new: str) -> httpx2.Response:
    body = {"current_password": current, "new_password": new}
    return client.call("POST", "/v1/auth/password", headers, body)


def request_reset(client: Client, target: str, by: dict[str, str]) -> httpx2.Response:
    return client.call("POST", f"/v1/members/{target}/password-reset", by)


def use_reset(client: Client, token: str, password: str = OTHER) -> httpx2.Response:
    body = {"token": token, "password": password}
    return client.call("POST", "/v1/auth/password-reset/accept", body=body)


def test_password_change_ends_other_sessions(client: Client, user: tuple[UUID, str]) -> None:
    """Öbür çalışma alanındaki oturum da düşer; değiştiren tarayıcı yeni oturumla sürer."""
    reset_limits(client.stack)
    here, there = (
        headers_of(client.login(user[1], "ortak-parola", tenant_id=str(demo_id(tenant))))
        for tenant in (A, B)
    )
    assert code(change(client, here, "yanlış", OTHER)) == (403, "FORBIDDEN")
    for bad in ("kisa", user[1].upper()):
        assert code(change(client, here, "ortak-parola", bad)) == (422, "VALIDATION_FAILED")
    assert me(client, there).status_code == 200
    changed = change(client, here, "ortak-parola", OTHER)
    fresh = headers_of(changed)
    assert changed.json()["tenant"]["name"] == A
    assert me(client, fresh).json() == changed.json()
    for old in (here, there):
        assert code(me(client, old)) == (401, "UNAUTHENTICATED")
    assert code(change(client, fresh, OTHER, OTHER)) == (422, "VALIDATION_FAILED")
    assert client.login(user[1], "ortak-parola").status_code == 401
    assert client.login(user[1], OTHER, tenant_id=str(demo_id(B))).status_code == 200


def test_password_guesses_are_limited_in_session(client: Client) -> None:
    """Açık kalmış oturumu bulan kişi parolayı sınırsız deneyemez."""
    _, headers = join(client, A, "viewer")
    for _ in range(10):
        assert code(change(client, headers, "yanlış", OTHER)) == (403, "FORBIDDEN")
    assert code(change(client, headers, PASSWORD, OTHER)) == (429, "RATE_LIMITED")
    reset_limits(client.stack)


def test_login_racing_with_password_change(
    client: Client, admin: psycopg.Connection[Any], user: tuple[UUID, str]
) -> None:
    """Eski parola denetlenirken parola değişirse oturum açılmaz."""
    reset_limits(client.stack)
    with ThreadPoolExecutor(1) as worker:
        with admin.transaction():
            admin.execute(
                "UPDATE user_account SET password_hash = %s, sessions_valid_after = now()"
                " WHERE id = %s",
                [hash_password(OTHER), user[0]],
            )
            login = worker.submit(client.login, user[1], "ortak-parola", tenant_id=str(demo_id(A)))
            time.sleep(1)
            assert not login.done()
        assert code(login.result()) == (401, "UNAUTHENTICATED")


def test_logout_all_and_closing_member_sessions(client: Client, user: tuple[UUID, str]) -> None:
    def sessions() -> list[dict[str, str]]:
        return [
            headers_of(client.login(user[1], "ortak-parola", tenant_id=str(demo_id(tenant))))
            for tenant in (A, A, B)
        ]

    reset_limits(client.stack)
    first, second, other = sessions()
    path = f"/v1/members/{user[0]}/sessions"
    assert client.call("DELETE", path, client.session(A)).status_code == 204
    assert [me(client, h).status_code for h in (first, second, other)] == [401, 401, 200]

    first, second, other = sessions()
    response = client.call("POST", "/v1/auth/logout-all", first)
    assert response.status_code == 204
    assert "max-age=0" in response.headers["Set-Cookie"].lower()
    assert [me(client, h).status_code for h in (first, second, other)] == [401, 401, 401]


def test_reset_link_sets_password_once(client: Client) -> None:
    address, headers = join(client, A, "viewer")
    target = user_id(client, headers)
    replaced = request_reset(client, target, client.session(A)).json()["token"]
    token = request_reset(client, target, client.session(A)).json()["token"]
    path = "/v1/auth/password-reset"
    assert code(client.call("POST", path, body={"token": replaced})) == (404, "NOT_FOUND")
    described = client.call("POST", path, body={"token": token})
    assert described.json() == {"email": address, "tenant_name": A}
    assert_matches_contract(described, SPEC["paths"][path]["post"])
    assert me(client, headers).status_code == 200  # bağlantı vermek tek başına oturum düşürmez
    assert code(use_reset(client, token, "kisa")) == (422, "VALIDATION_FAILED")
    assert use_reset(client, token).status_code == 204
    assert code(me(client, headers)) == (401, "UNAUTHENTICATED")
    assert client.login(address, PASSWORD).status_code == 401
    assert client.login(address, OTHER).status_code == 200
    assert code(use_reset(client, token)) == (404, "NOT_FOUND")


def test_reset_cannot_take_over_accounts(
    client: Client, admin: psycopg.Connection[Any], user: tuple[UUID, str]
) -> None:
    """Başka çalışma alanına da üye hesap, sahibin hesabı ve kişinin kendisi sıfırlanamaz."""
    owner, manager = client.session(A), client.session(A, "admin")
    assert code(request_reset(client, str(user[0]), owner)) == (409, "INVALID_STATE")
    owner_id = str(demo_id(A, "owner"))
    assert code(request_reset(client, owner_id, manager)) == (403, "FORBIDDEN")
    assert code(request_reset(client, owner_id, owner)) == (409, "INVALID_STATE")

    # Kural bağlantı kullanılırken de geçerlidir: askıdaki alan da sayılır.
    target = member(client, A)
    token = request_reset(client, target, owner).json()["token"]
    other = uuid4()
    admin.execute(
        "INSERT INTO tenant (id, name, status) VALUES (%s, %s, 'suspended')", [other, str(other)]
    )
    admin.execute("INSERT INTO membership VALUES (%s, %s, 'viewer')", [other, target])
    assert code(use_reset(client, token)) == (404, "NOT_FOUND")
    admin.execute("DELETE FROM membership WHERE tenant_id = %s", [other])
    admin.execute("DELETE FROM tenant WHERE id = %s", [other])
    admin.execute("UPDATE password_reset SET expires_at = now() WHERE user_id = %s", [target])
    assert code(use_reset(client, token)) == (404, "NOT_FOUND")


def test_reset_link_falls_with_rights_and_password_change(client: Client) -> None:
    _, manager = join(client, A, "admin")
    first = request_reset(client, member(client, A), manager).json()["token"]
    path = f"/v1/members/{user_id(client, manager)}"
    assert client.call("PATCH", path, client.session(A), {"role": "viewer"}).status_code == 200
    _, headers = join(client, A, "viewer")
    second = request_reset(client, user_id(client, headers), client.session(A)).json()["token"]
    assert change(client, headers, PASSWORD, OTHER).status_code == 200
    for token in (first, second):
        assert code(use_reset(client, token, "ucuncu-bir-parola")) == (404, "NOT_FOUND")


def test_password_changes_are_audited(client: Client, admin: psycopg.Connection[Any]) -> None:
    _, headers = join(client, A, "viewer")
    target = user_id(client, headers)
    change(client, headers, PASSWORD, OTHER)
    token = request_reset(client, target, client.session(A)).json()["token"]
    use_reset(client, token, PASSWORD)
    rows = admin.execute(
        "SELECT action, actor_id::text, metadata FROM audit_event WHERE object_id = %s"
        " AND action LIKE 'password.%%' ORDER BY created_at",
        [target],
    ).fetchall()
    assert rows == [
        ("password.changed", target, {}),
        ("password.reset_requested", str(demo_id(A, "owner")), {}),
        ("password.reset", target, {}),
    ]


# --- İki adımlı giriş ---


def rewind(admin: psycopg.Connection[Any], address: str) -> None:
    """Kod 30 saniyede bir değişir; beklemek yerine kullanılmış sayılan adım silinir."""
    admin.execute("UPDATE user_account SET totp_last_step = 0 WHERE email = %s", [address])


def test_second_step_is_asked_at_login(client: Client, admin: psycopg.Connection[Any]) -> None:
    address, headers = join(client, A, "viewer")
    _, other = address, headers_of(client.login(address, PASSWORD))
    start_totp(client, headers)
    assert client.login(address, PASSWORD).status_code == 200  # doğrulanmadan sorulmaz
    fresh, secret, recovery = enable_totp(client, headers)
    # Yalnızca parolayla açılmış oturumlar düşer.
    assert [me(client, h).status_code for h in (headers, other, fresh)] == [401, 401, 200]

    assert code(client.login(address, PASSWORD)) == (401, "TOTP_REQUIRED")
    assert code(client.login(address, "yanlış", code=totp(secret))) == (401, "UNAUTHENTICATED")
    # Kurulumda kullanılan kod girişte yinelenemez.
    assert code(client.login(address, PASSWORD, code=totp(secret, -1))) == (401, "TOTP_INVALID")
    rewind(admin, address)
    again = totp(secret)
    assert client.login(address, PASSWORD, code=again).status_code == 200
    assert code(client.login(address, PASSWORD, code=again)) == (401, "TOTP_INVALID")
    assert client.login(address, PASSWORD, code=recovery[0].upper()).status_code == 200
    assert code(client.login(address, PASSWORD, code=recovery[0])) == (401, "TOTP_INVALID")
    status = client.call("GET", "/v1/auth/totp", fresh).json()
    assert status["recovery_codes_left"] == len(recovery) - 1
    # Parola bağlantısı ikinci adımı kaldırmaz.
    target = user_id(client, fresh)
    token = request_reset(client, target, client.session(A)).json()["token"]
    assert use_reset(client, token).status_code == 204
    assert code(client.login(address, OTHER)) == (401, "TOTP_REQUIRED")


def test_same_code_cannot_open_two_sessions(client: Client, admin: psycopg.Connection[Any]) -> None:
    address, headers = join(client, A, "viewer")
    _, secret, _ = enable_totp(client, headers)
    rewind(admin, address)
    once = totp(secret)
    with ThreadPoolExecutor(5) as pool:
        codes = sorted(
            r.status_code
            for r in pool.map(lambda _: client.login(address, PASSWORD, code=once), range(5))
        )
    assert codes == [200, 401, 401, 401, 401]


def test_code_guesses_are_limited(client: Client) -> None:
    address, headers = join(client, A, "viewer")
    _, _, recovery = enable_totp(client, headers)
    guesses = [client.login(address, PASSWORD, code="abc") for _ in range(10)]
    assert {code(guess) for guess in guesses} == {(401, "TOTP_INVALID")}
    assert code(client.login(address, PASSWORD, code=recovery[0])) == (429, "RATE_LIMITED")
    reset_limits(client.stack)
    assert client.login(address, PASSWORD, code=recovery[0]).status_code == 200


def test_workspaces_are_named_after_the_second_step(
    client: Client, admin: psycopg.Connection[Any], user: tuple[UUID, str]
) -> None:
    """Yalnızca parolayı bilen, kişinin nerelere üye olduğunu öğrenemez; seçim kodu tüketmez."""
    reset_limits(client.stack)
    admin.execute(
        "UPDATE user_account SET password_hash = %s WHERE id = %s",
        [hash_password(PASSWORD), user[0]],
    )
    here = headers_of(client.login(user[1], PASSWORD, tenant_id=str(demo_id(A))))
    _, secret, _ = enable_totp(client, here)
    rewind(admin, user[1])
    asked = client.login(user[1], PASSWORD)
    assert code(asked) == (401, "TOTP_REQUIRED")
    assert not asked.json().get("details")
    once = totp(secret)
    assert code(client.login(user[1], PASSWORD, code=once)) == (422, "VALIDATION_FAILED")
    chosen = client.login(user[1], PASSWORD, code=once, tenant_id=str(demo_id(B)))
    assert chosen.json()["tenant"]["name"] == B
    # Başka çalışma alanına da üye hesabın koruması buradan kaldırılamaz.
    path = f"/v1/members/{user[0]}/totp"
    assert code(client.call("DELETE", path, client.session(A))) == (409, "INVALID_STATE")


def test_second_step_needs_password_and_code(client: Client) -> None:
    _, headers = join(client, A, "viewer")
    path = "/v1/auth/totp"
    assert code(client.call("POST", f"{path}/confirm", headers, {"code": "123456"})) == (
        409,
        "INVALID_STATE",
    )
    wrong = client.call("POST", path, headers, {"password": "yanlış"})
    assert code(wrong) == (403, "FORBIDDEN")
    start_totp(client, headers)
    bad = client.call("POST", f"{path}/confirm", headers, {"code": "abc"})
    assert code(bad) == (403, "TOTP_INVALID")
    fresh, _, recovery = enable_totp(client, headers)
    assert code(client.call("POST", path, fresh, {"password": PASSWORD})) == (409, "INVALID_STATE")
    for password, given, expected in (
        ("yanlış", recovery[0], (403, "FORBIDDEN")),
        (PASSWORD, "abc", (403, "TOTP_INVALID")),
    ):
        body = {"password": password, "code": given}
        assert code(client.call("POST", f"{path}/disable", fresh, body)) == expected
    body = {"password": PASSWORD, "code": recovery[0]}
    assert client.call("POST", f"{path}/disable", fresh, body).status_code == 204
    assert code(client.call("POST", f"{path}/disable", fresh, body)) == (409, "INVALID_STATE")
    assert client.call("GET", path, fresh).json() == {"enabled_at": None, "recovery_codes_left": 0}


def test_lost_phone_is_reset_by_manager_or_command(
    client: Client, admin: psycopg.Connection[Any], owner_db: psycopg.Connection[Any]
) -> None:
    address, headers = join(client, A, "viewer")
    target = user_id(client, headers)

    def shown() -> bool:
        items = client.call("GET", "/v1/members?limit=100", client.session(A)).json()["items"]
        return next(bool(item["totp_enabled"]) for item in items if item["id"] == target)

    fresh, _, _ = enable_totp(client, headers)
    assert shown()
    path = f"/v1/members/{target}/totp"
    assert client.call("DELETE", path, client.session(A, "admin")).status_code == 204
    assert not shown()
    assert client.login(address, PASSWORD).status_code == 200
    enable_totp(client, fresh)
    reset_totp(owner_db, address)
    assert client.login(address, PASSWORD).status_code == 200
    with pytest.raises(ValueError, match="hesap yok"):
        reset_totp(owner_db, new_email())

    owner = str(demo_id(A, "owner"))
    assert code(client.call("DELETE", f"/v1/members/{owner}/totp", client.session(A))) == (
        409,
        "INVALID_STATE",
    )
    by_admin = client.call("DELETE", f"/v1/members/{owner}/totp", client.session(A, "admin"))
    assert code(by_admin) == (403, "FORBIDDEN")
    rows = admin.execute(
        "SELECT action, actor_type FROM audit_event WHERE object_id = %s"
        " AND action LIKE 'totp.%%' ORDER BY created_at",
        [target],
    ).fetchall()
    assert rows == [
        ("totp.enabled", "user"),
        ("totp.reset", "user"),
        ("totp.enabled", "user"),
        ("totp.reset", "system"),
    ]


def test_second_step_secrets_are_not_readable(
    client: Client, admin: psycopg.Connection[Any], stack: Stack
) -> None:
    address, headers = join(client, A, "viewer")
    _, secret, recovery = enable_totp(client, headers)
    row = admin.execute(
        "SELECT u::text, totp_secret_ciphertext FROM user_account u WHERE email = %s", [address]
    ).fetchone()
    assert row is not None
    assert secret.encode() not in row[1]
    assert not any(value in row[0] for value in (secret, *recovery))
    url = stack.database_url("docflow_app", "DOCFLOW_APP_PASSWORD")
    with (
        psycopg.connect(url, autocommit=True) as connection,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        tenant_transaction(connection, demo_id(A)),
    ):
        connection.execute("SELECT totp_secret_ciphertext FROM user_account")


# --- İşletim komutları ---


@pytest.fixture
def owner_db(stack: Stack) -> Iterator[psycopg.Connection[Any]]:
    url = stack.database_url("docflow_owner", "DOCFLOW_OWNER_PASSWORD")
    with psycopg.connect(url, autocommit=True) as connection:
        yield connection


def test_first_workspace_is_opened_by_command(
    client: Client, owner_db: psycopg.Connection[Any]
) -> None:
    """Komuttan sonra sahip parolasını koyar, girer ve fatura akışını hazır bulur."""
    reset_limits(client.stack)
    path = Path(__file__).resolve().parents[2] / "packages/contracts/schemas/invoice.v1.json"
    definition = json.loads(path.read_text(encoding="utf-8"))
    name, address = f"Yeni {uuid4()}", new_email()
    token = create_workspace(owner_db, name, address.upper(), definition)
    assert token is not None
    assert client.login(address, PASSWORD).status_code == 401
    assert use_reset(client, token, PASSWORD).status_code == 204
    login = client.login(address, PASSWORD)
    assert (login.json()["role"], login.json()["tenant"]["name"]) == ("owner", name)
    flows = client.call("GET", "/v1/flows", headers_of(login)).json()["items"]
    assert [flow["name"] for flow in flows] == ["Alış faturaları"]
    for bad in ((name, address), (" ", address), ("Başka", "gecersiz")):
        with pytest.raises(ValueError, match="ad"):
            create_workspace(owner_db, *bad, definition)
    # Parolası olan kişi için bağlantı üretilmez; iki alana birden sahiptir.
    assert create_workspace(owner_db, f"İkinci {uuid4()}", address, definition) is None
    assert code(client.login(address, PASSWORD)) == (422, "VALIDATION_FAILED")
    # Yöneticinin sıfırlayamadığı bu hesabı yalnızca işletim komutu sıfırlar.
    assert use_reset(client, reset_password(owner_db, address)).status_code == 204
    assert client.login(address, PASSWORD).status_code == 401
    with pytest.raises(ValueError, match="hesap yok"):
        reset_password(owner_db, new_email())


def test_documented_command_prints_link(client: Client) -> None:
    """docs/14'teki komut; imajda da çalışır ve çıktısı yalnızca bağlantıyı taşır."""
    address = enroll(client, A, "viewer")
    command = ["python", "-m", "docflow_core.admin", "reset-password", address]
    output = client.stack.compose("run", "--rm", "--no-deps", "migrate", *command)
    assert use_reset(client, output.strip().rpartition("#")[2]).status_code == 204
    assert client.login(address, OTHER).status_code == 200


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


def test_key_names_its_creator_while_a_member(client: Client) -> None:
    """Anahtarı açık bırakılan üye çıkarılınca adı görünmez, anahtar çalışır."""
    address, manager = join(client, A, "admin")
    created = client.call("POST", "/v1/api-keys", manager, KEY_BODY).json()

    def creator() -> str | None:
        listed = client.call("GET", "/v1/api-keys", client.session(A)).json()["items"]
        found = next(key for key in listed if key["id"] == created["api_key"]["id"])
        value: str | None = found["created_by"]
        return value

    assert created["api_key"]["created_by"] == creator() == address
    path = f"/v1/members/{user_id(client, manager)}?keep_api_keys=true"
    assert client.call("DELETE", path, client.session(A)).status_code == 204
    assert creator() is None
    headers = {"X-API-Key": created["secret"]}
    assert client.call("GET", "/v1/flows", headers).status_code == 200


def test_removed_member_loses_own_keys(client: Client, admin: psycopg.Connection[Any]) -> None:
    """Aynı kişinin başka çalışma alanındaki ve başkasının bu alandaki anahtarı çalışır."""
    address, manager = join(client, A, "admin")
    target = user_id(client, manager)
    mine = client.call("POST", "/v1/api-keys", manager, KEY_BODY | {"name": "Ayrılan"}).json()
    closed = client.call("POST", "/v1/api-keys", manager, KEY_BODY | {"name": "Eski"}).json()
    client.call("DELETE", f"/v1/api-keys/{closed['api_key']['id']}", manager)
    _, others = client.api_key(A)
    elsewhere_id, elsewhere = client.api_key(B)
    admin.execute("UPDATE api_key SET created_by = %s WHERE id = %s", [target, elsewhere_id])
    members = client.call("GET", "/v1/members?limit=100", client.session(A)).json()["items"]
    assert next(m["api_keys"] for m in members if m["email"] == address) == ["Ayrılan"]

    assert client.call("DELETE", f"/v1/members/{target}", client.session(A)).status_code == 204
    headers = {"X-API-Key": mine["secret"]}
    assert code(client.call("GET", "/v1/flows", headers)) == (401, "UNAUTHENTICATED")
    for working in (others, elsewhere):
        assert client.call("GET", "/v1/flows", working).status_code == 200
    audited = admin.execute(
        "SELECT object_id::text, count(*) FROM audit_event"
        " WHERE action = 'api_key.revoked' AND object_id = ANY(%s) GROUP BY 1",
        [[mine["api_key"]["id"], closed["api_key"]["id"]]],
    ).fetchall()
    assert dict(audited) == {mine["api_key"]["id"]: 1, closed["api_key"]["id"]: 1}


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
    names = {
        "auth_user",
        "auth_tenants",
        "auth_session",
        "auth_api_key",
        "auth_password_reset",
        "auth_invitation",
        "auth_totp",
        "auth_only_member",
    }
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
