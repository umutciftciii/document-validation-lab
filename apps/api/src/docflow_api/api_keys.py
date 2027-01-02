"""API anahtarı uçları: `/v1/api-keys`. Gizli değer yalnızca oluşturma yanıtında görünür."""

import secrets
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from psycopg.rows import class_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from docflow_api.access import MANAGERS, Access, ApiScope, Principal, digest
from docflow_api.errors import not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql

router = APIRouter(prefix="/v1/api-keys")
Manager = Annotated[Principal, Depends(Access(None, MANAGERS))]
# RLS yalnızca üyelerin hesabını gösterir: çıkarılan üyenin e-postası boş kalır.
KEYS = (
    "SELECT * FROM (SELECT k.id, k.name, k.prefix, k.scopes, u.email AS created_by, k.created_at,"
    " k.expires_at, k.revoked_at, k.last_used_at"
    " FROM api_key k LEFT JOIN user_account u ON u.id = k.created_by) AS api_key"
)


class ApiKey(Item):
    name: str
    prefix: str
    scopes: list[ApiScope]
    created_by: str | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


class ApiKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    scopes: list[ApiScope] = Field(min_length=1)
    expires_at: AwareDatetime | None = None

    @field_validator("scopes")
    @classmethod
    def unique(cls, value: list[ApiScope]) -> list[ApiScope]:
        if len(set(value)) != len(value):
            raise ValueError("kapsam tekrarı")
        return value

    @field_validator("expires_at")
    @classmethod
    def in_future(cls, value: datetime | None) -> datetime | None:
        if value is not None and value <= datetime.now(UTC):
            raise ValueError("geçmiş tarih")
        return value


class ApiKeyCreated(BaseModel):
    api_key: ApiKey
    secret: str


@router.get("")
def list_api_keys(principal: Manager, request: Annotated[PageRequest, Depends()]) -> Page[ApiKey]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(ApiKey))
            .execute(f"{KEYS}{page_sql()}", request.parameters)
            .fetchall()
        )
    return request.page(rows)


@router.post("", status_code=201)
def create_api_key(body: ApiKeyCreate, principal: Manager) -> ApiKeyCreated:
    prefix = f"dfk_{secrets.token_hex(6)}"
    secret = f"{prefix}.{secrets.token_urlsafe(32)}"
    with principal.transaction() as connection:
        connection.execute(
            "INSERT INTO api_key"
            " (tenant_id, name, prefix, secret_hash, scopes, created_by, expires_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                principal.tenant_id,
                body.name,
                prefix,
                digest(secret),
                body.scopes,
                principal.actor_id,
                body.expires_at,
            ],
        )
        key = (
            connection.cursor(row_factory=class_row(ApiKey))
            .execute(f"{KEYS} WHERE prefix = %s", [prefix])
            .fetchone()
        )
        assert key is not None  # noqa: S101
        principal.audit(
            connection, "api_key.created", "api_key", key.id, {"scopes": list(body.scopes)}
        )
    return ApiKeyCreated(api_key=key, secret=secret)


@router.delete("/{api_key_id}", status_code=204)
def revoke_api_key(api_key_id: UUID, principal: Manager) -> None:
    """Tekrarı zararsızdır; ilk iptal zamanı korunur."""
    with principal.transaction() as connection:
        revoked = connection.execute(
            "UPDATE api_key SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
            [api_key_id],
        )
        if revoked.rowcount:
            principal.audit(connection, "api_key.revoked", "api_key", api_key_id)
            return
        known = connection.execute("SELECT FROM api_key WHERE id = %s", [api_key_id])
        if known.fetchone() is None:
            raise not_found()
