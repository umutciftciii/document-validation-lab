"""Uç testlerinin ortak API istemcisi ve denetimleri."""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx2
import redis
import yaml
from docflow_core.seed import TENANTS, demo_id
from jsonschema import Draft202012Validator, FormatChecker
from reportlab.pdfgen.canvas import Canvas

if TYPE_CHECKING:
    from .conftest import Stack

CONTRACTS = Path(__file__).resolve().parents[2] / "packages" / "contracts"
SPEC: dict[str, Any] = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
A, B = TENANTS
# Biçimi doğru, içeriği boş; dosyanın kendisi bu pakette açılmaz.
PDF = b"%PDF-1.7\n%%EOF\n"
KEY_BODY = {"name": "test", "scopes": ["flows:read"]}


class Client:
    """API istemcisi; kimlik bilgisi açıkça verilir."""

    def __init__(self, stack: Stack) -> None:
        self.stack = stack
        self.http = httpx2.Client(
            base_url=f"http://127.0.0.1:{stack.values['API_PORT']}", timeout=15, trust_env=False
        )
        self.sessions: dict[tuple[str, str], dict[str, str]] = {}
        self.results: dict[str, str] = {}

    def call(
        self, method: str, path: str, headers: dict[str, str] | None = None, body: Any = None
    ) -> httpx2.Response:
        self.http.cookies.clear()
        return self.http.request(method, path, headers=headers, json=body)

    def upload(
        self,
        headers: dict[str, str] | None,
        content: bytes = PDF,
        *,
        tenant: str = "Demo A",
        key: str | None = None,
        filename: str = "fatura.pdf",
        mime_type: str = "application/pdf",
        data: dict[str, str] | None = None,
    ) -> httpx2.Response:
        self.http.cookies.clear()
        return self.http.post(
            "/v1/documents",
            headers={"Idempotency-Key": key or str(uuid4()), **(headers or {})},
            files={"file": (filename, content, mime_type)},
            data={"flow_id": str(demo_id(tenant, "flow"))} if data is None else data,
        )

    def document(self, tenant: str) -> str:
        response = self.upload(self.session(tenant), tenant=tenant)
        assert response.status_code == 202, response.text
        identifier: str = response.json()["document_id"]
        return identifier

    def processed(self, tenant: str) -> str:
        """Sonucu hazır belge; tenant başına bir kez üretilir."""
        if tenant not in self.results:
            headers = self.session(tenant)
            response = self.upload(headers, readable_pdf(), tenant=tenant)
            path = f"/v1/documents/{response.json()['document_id']}"
            for _ in range(200):
                if self.call("GET", path, headers).json()["status"] == "needs_review":
                    break
                time.sleep(0.2)
            else:
                raise AssertionError("belge işlenmedi")
            self.results[tenant] = path.rpartition("/")[2]
        return self.results[tenant]

    def login(self, email: str, password: str | None = None, **extra: str) -> httpx2.Response:
        password = password or self.stack.values["DOCFLOW_DEMO_PASSWORD"]
        body = {"email": email, "password": password, **extra}
        return self.call("POST", "/v1/auth/login", body=body)

    def new_session(self, tenant: str, role: str) -> dict[str, str]:
        response = self.login(email(tenant, role))
        assert response.status_code == 200, response.text
        return {
            "Cookie": f"docflow_session={response.cookies['docflow_session']}",
            "X-CSRF-Token": response.json()["csrf_token"],
        }

    def session(self, tenant: str, role: str = "owner") -> dict[str, str]:
        key = (tenant, role)
        if key not in self.sessions:
            self.sessions[key] = self.new_session(tenant, role)
        return self.sessions[key]

    def api_key(self, tenant: str, **extra: Any) -> tuple[str, dict[str, str]]:
        response = self.call(
            "POST", "/v1/api-keys", self.session(tenant), {**KEY_BODY, "name": tenant, **extra}
        )
        assert response.status_code == 201, response.text
        return response.json()["api_key"]["id"], {"X-API-Key": response.json()["secret"]}


def readable_pdf(pages: int = 1, **options: Any) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, **options)
    for _ in range(pages):
        canvas.drawString(72, 72, "sentetik")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def email(tenant: str, role: str) -> str:
    return f"{role}@{tenant.lower().replace(' ', '-')}.example"


def reset_limits(stack: Stack) -> None:
    with redis.Redis.from_url(stack.settings.queue_url.get_secret_value()) as valkey:
        keys = valkey.keys("docflow:login:*")
        if keys:
            valkey.delete(*keys)


def code(response: httpx2.Response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def assert_matches_contract(response: httpx2.Response, operation: dict[str, Any]) -> None:
    content = operation["responses"][str(response.status_code)].get("content")
    if content is None:
        assert response.content == b""
        return
    if "image/png" in content:
        assert response.headers["Content-Type"] == "image/png"
        assert response.headers["Cache-Control"] == "private, no-store"
        assert response.content.startswith(b"\x89PNG")
        return
    schema = {**content["application/json"]["schema"], "components": SPEC["components"]}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(response.json())
