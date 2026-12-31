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
COLUMNS = "id, name, prefix, scopes, created_at, expires_at, revoked_at, last_used_at"


class ApiKey(Item):
    name: str
    prefix: str
    scopes: list[ApiScope]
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
            .execute(f"SELECT {COLUMNS} FROM api_key{page_sql()}", request.parameters)  # noqa: S608
            .fetchall()
        )
    return request.page(rows)


@router.post("", status_code=201)
def create_api_key(body: ApiKeyCreate, principal: Manager) -> ApiKeyCreated:
    prefix = f"dfk_{secrets.token_hex(6)}"
    secret = f"{prefix}.{secrets.token_urlsafe(32)}"
    with principal.transaction() as connection:
        key = (
            connection.cursor(row_factory=class_row(ApiKey))
            .execute(
                "INSERT INTO api_key"  # noqa: S608
                " (tenant_id, name, prefix, secret_hash, scopes, created_by, expires_at)"
                f" VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {COLUMNS}",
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
