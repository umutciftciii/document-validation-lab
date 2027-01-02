"""Web sunucusu: API'ye aynı kaynaktan geçiş ve sayfa güvenlik başlıkları."""

from __future__ import annotations

import re
from collections.abc import Iterator
from uuid import uuid4

import httpx2
import pytest
from docflow_core.seed import demo_id

from .client import SPEC, A, assert_matches_contract, code, email, readable_pdf, reset_limits
from .conftest import Stack, eventually

pytestmark = pytest.mark.stack


@pytest.fixture
def browser(stack: Stack) -> Iterator[httpx2.Client]:
    """Çerezi tarayıcı gibi kendisi taşır; yalnızca web adresini bilir."""
    base = f"http://127.0.0.1:{stack.values['WEB_PORT']}"
    with httpx2.Client(base_url=base, timeout=30, trust_env=False) as client:
        yield client


def sign_in(browser: httpx2.Client, stack: Stack) -> dict[str, str]:
    reset_limits(stack)
    body = {"email": email(A, "owner"), "password": stack.values["DOCFLOW_DEMO_PASSWORD"]}
    response = browser.post("/v1/auth/login", json=body)
    assert response.status_code == 200, response.text
    cookie = response.headers["Set-Cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_document_flow_through_the_web_origin(browser: httpx2.Client, stack: Stack) -> None:
    assert code(browser.get("/v1/auth/me")) == (401, "UNAUTHENTICATED")
    csrf = sign_in(browser, stack)
    data = {"flow_id": str(demo_id(A, "flow"))}
    files = {"file": ("fatura.pdf", readable_pdf(2), "application/pdf")}
    assert code(browser.post("/v1/documents", data=data, files=files)) == (403, "CSRF_FAILED")
    headers = csrf | {"Idempotency-Key": str(uuid4())}
    accepted = browser.post("/v1/documents", data=data, files=files, headers=headers)
    assert accepted.status_code == 202, accepted.text
    path = f"/v1/documents/{accepted.json()['document_id']}"
    eventually(lambda: browser.get(path).json()["status"] == "needs_review", 45, 0.2)
    operations = SPEC["paths"]
    result = browser.get(f"{path}/result")
    assert_matches_contract(result, operations["/v1/documents/{document_id}/result"]["get"])
    page = browser.get(f"{path}/pages/2")
    assert_matches_contract(page, operations["/v1/documents/{document_id}/pages/{page}"]["get"])
    assert browser.post("/v1/auth/logout", headers=csrf).status_code == 204
    assert code(browser.get(path)) == (401, "UNAUTHENTICATED")


def test_large_and_too_large_uploads(browser: httpx2.Client, stack: Stack) -> None:
    """Web sunucusunun kendi gövde sınırı API'nin sınırından önce devreye girmez."""
    csrf = sign_in(browser, stack)
    data = {"flow_id": str(demo_id(A, "flow"))}
    limit = 15 * 1024 * 1024
    for size, expected in ((limit, 202), (limit + 1, 413)):
        content = b"%PDF-1.7\n".ljust(size, b"\0")
        response = browser.post(
            "/v1/documents",
            data=data,
            files={"file": ("buyuk.pdf", content, "application/pdf")},
            headers=csrf | {"Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == expected, response.text


def test_visitors_do_not_share_the_login_limit(browser: httpx2.Client, stack: Stack) -> None:
    reset_limits(stack)

    def attempt(forwarded: str) -> int:
        body = {"email": email(A, "owner"), "password": "yanlış"}
        headers = {"X-Forwarded-For": forwarded}
        return browser.post("/v1/auth/login", json=body, headers=headers).status_code

    assert [attempt("203.0.113.7") for _ in range(11)] == [401] * 10 + [429]
    assert attempt("203.0.113.8") == 401
    # İstemci listenin başına ne yazarsa yazsın vekilin gördüğü adres sayılır.
    assert attempt("198.51.100.1, 203.0.113.7") == 429
    # API'ye doğrudan gelen, adresini anahtarsız yazamaz.
    for _ in range(10):
        direct(stack, "203.0.113.9")
    assert direct(stack, "203.0.113.10") == 429
    reset_limits(stack)


def direct(stack: Stack, address: str) -> int:
    return httpx2.post(
        f"http://127.0.0.1:{stack.values['API_PORT']}/v1/auth/login",
        json={"email": email(A, "viewer"), "password": "yanlış"},
        headers={"X-DocFlow-Client-Address": address, "X-DocFlow-Web-Key": "uydurma"},
        timeout=15,
        trust_env=False,
    ).status_code


def test_only_the_api_paths_are_forwarded(browser: httpx2.Client) -> None:
    for path in ("/readyz", "/v1/../readyz", "/v1/%2e%2e/readyz"):
        response = browser.get(path)
        assert "postgres" not in response.text, path
    assert browser.get("/_next/image?url=%2Fhealthz&w=64&q=75").status_code == 404


def test_pages_have_a_strict_policy(browser: httpx2.Client) -> None:
    policies = set()
    for path in ("/giris", "/", "/davet", "/parola", f"/belgeler/{uuid4()}"):
        response = browser.get(path)
        assert response.status_code == 200
        policy = response.headers["Content-Security-Policy"]
        nonce = re.search(r"'nonce-([^']+)'", policy)
        assert nonce is not None
        assert "unsafe" not in policy
        assert "frame-ancestors 'none'" in policy
        scripts = re.findall(r"<script\b[^>]*>", response.text)
        assert scripts
        assert all(f'nonce="{nonce[1]}"' in script for script in scripts)
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        policies.add(policy)
    assert len(policies) == 5  # nonce her istekte yenilenir
