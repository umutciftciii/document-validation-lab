"""Kimlik ve yetki. Her uç, sözleşmedeki `x-scope` ve `x-roles` değerlerini `Access` ile bildirir.

Uçlar tenant'ı istekten almaz; yalnızca doğrulanmış `Principal` taşır.
"""

import hashlib
import hmac
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import psycopg
from docflow_core.db import tenant_transaction
from fastapi import Request
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from docflow_api.errors import ApiError, unauthenticated

type Connection = psycopg.Connection[Any]
type Role = Literal["owner", "admin", "reviewer", "developer", "viewer"]
type ApiScope = Literal[
    "documents:read",
    "documents:write",
    "results:read",
    "reviews:write",
    "flows:read",
    "flows:write",
    "schemas:read",
    "schemas:write",
    "webhooks:manage",
]

SESSION_COOKIE = "docflow_session"
EVERYONE = frozenset({"owner", "admin", "reviewer", "developer", "viewer"})
MANAGERS = frozenset({"owner", "admin"})


def digest(secret: str) -> bytes:
    """Rastgele 256 bitlik değerler için; parola özeti değildir."""
    return hashlib.sha256(secret.encode()).digest()


def csrf_token(session_token: str) -> str:
    """Oturum belirtecinden türer: saklanmaz ve oturum belirtecini ele vermez."""
    return hmac.new(session_token.encode(), b"docflow-csrf", hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class SessionInfo:
    id: UUID
    email: str
    tenant_name: str
    role: str
    expires_at: datetime
    csrf_token: str


@dataclass(frozen=True)
class Principal:
    pool: ConnectionPool[Connection]
    tenant_id: UUID
    actor_type: Literal["user", "api_key"]
    actor_id: UUID
    session: SessionInfo | None = None
    request_id: UUID | None = None

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Yalnızca bu tenant'ın satırlarını gören işlem."""
        with self.pool.connection() as connection, tenant_transaction(connection, self.tenant_id):
            yield connection

    def limit(self, connection: Connection, table: str, most: int) -> None:
        """Kayıt eklemeden önce çağrılır. Aynı anda gelen iki istek sınırı birlikte aşamaz."""
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"{table}:{self.tenant_id}"]
        )
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        count = connection.execute(query).fetchone()
        if count is not None and count[0] >= most:
            raise ApiError(409, "INVALID_STATE", f"En çok {most} kayıt tanımlanabilir.")

    def audit(
        self,
        connection: Connection,
        action: str,
        object_type: str,
        object_id: UUID,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """İşlemle aynı transaction'da yazılır. `metadata` içerik ve kişisel veri taşımaz."""
        connection.execute(
            "INSERT INTO audit_event"
            " (tenant_id, actor_type, actor_id, action, object_type, object_id, metadata)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                self.tenant_id,
                self.actor_type,
                self.actor_id,
                action,
                object_type,
                object_id,
                Jsonb(metadata or {}),
            ],
        )


@dataclass(frozen=True)
class Access:
    """Uç bağımlılığı. `scope` None ise uç yalnızca oturumla kullanılır."""

    scope: str | None
    roles: frozenset[str]

    def __call__(self, request: Request) -> Principal:
        pool: ConnectionPool[Connection] = request.app.state.pool
        key = request.headers.get("X-API-Key")
        if key is not None and self.scope is not None:
            principal = self._api_key(pool, key, self.scope)
        else:
            principal = self._session(pool, request)
        request.state.tenant_id = principal.tenant_id  # erişim loguna yazılır
        request.app.state.request_limiter.count(principal.tenant_id)
        return replace(principal, request_id=UUID(request.state.request_id))

    def _api_key(self, pool: ConnectionPool[Connection], key: str, scope: str) -> Principal:
        prefix = key.rpartition(".")[0]
        with pool.connection() as connection:
            row = connection.execute(
                "SELECT api_key_id, tenant_id, scopes FROM auth_api_key(%s, %s)",
                [prefix, digest(key)],
            ).fetchone()
        if row is None:
            raise unauthenticated()
        key_id, tenant_id, scopes = row
        if scope not in scopes:
            raise ApiError(403, "FORBIDDEN", "Anahtarın kapsamı bu işlem için yetersiz.")
        principal = Principal(pool, tenant_id, "api_key", key_id)
        with principal.transaction() as connection:
            connection.execute(
                "UPDATE api_key SET last_used_at = now() WHERE id = %s"
                " AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')",
                [key_id],
            )
        return principal

    def _session(self, pool: ConnectionPool[Connection], request: Request) -> Principal:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise unauthenticated()
        with pool.connection() as connection:
            row = connection.execute(
                "SELECT session_id, user_id, email, tenant_id, tenant_name, role, expires_at"
                " FROM auth_session(%s)",
                [digest(token)],
            ).fetchone()
        if row is None:
            raise unauthenticated()
        session_id, user_id, email, tenant_id, tenant_name, role, expires_at = row
        expected = csrf_token(token)
        if request.method not in {"GET", "HEAD"}:
            given = request.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(given.encode(), expected.encode()):
                raise ApiError(403, "CSRF_FAILED", "CSRF belirteci eksik veya hatalı.")
        if role not in self.roles:
            raise ApiError(403, "FORBIDDEN", "Rolünüz bu işlem için yetersiz.")
        info = SessionInfo(session_id, email, tenant_name, role, expires_at, expected)
        return Principal(pool, tenant_id, "user", user_id, info)
