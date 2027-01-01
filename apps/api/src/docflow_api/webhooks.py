"""Webhook hedefleri: `/v1/webhooks`. Gizli değer yalnızca oluşturma yanıtında görünür."""

import secrets
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from docflow_core.webhooks import SecretBox, split_target
from fastapi import APIRouter, Depends, Request
from psycopg.rows import class_row
from pydantic import BaseModel, ConfigDict, Field, field_validator

from docflow_api.access import Access, Principal
from docflow_api.errors import ApiError, not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql

router = APIRouter(prefix="/v1/webhooks")
Manager = Annotated[
    Principal, Depends(Access("webhooks:manage", frozenset({"owner", "admin", "developer"})))
]
type EventType = Literal[
    "document.needs_review", "document.approved", "document.rejected", "document.failed"
]
COLUMNS = "id, url, subscribed_events, enabled, created_at"
# Her olay her hedefe gider: sınırsız hedef, tek belgeyi istek yağmuruna çevirirdi.
MAX_ENDPOINTS = 10
DELIVERIES = (
    "(SELECT d.*, e.type AS event_type FROM webhook_delivery d"
    " JOIN webhook_event e ON e.id = d.event_id) delivery"
)


class Webhook(Item):
    url: str
    subscribed_events: list[EventType]
    enabled: bool


class WebhookDelivery(Item):
    event_id: UUID
    event_type: EventType
    attempt: int
    status: Literal["pending", "delivered", "failed", "dead"]
    http_status: int | None
    error: Literal["timeout", "connection_failed", "address_not_allowed"] | None
    next_retry_at: datetime | None


class WebhookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(max_length=2048)
    subscribed_events: list[EventType] = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def allowed(cls, value: str) -> str:
        split_target(value)
        return value

    @field_validator("subscribed_events")
    @classmethod
    def unique(cls, value: list[EventType]) -> list[EventType]:
        if len(set(value)) != len(value):
            raise ValueError("olay tekrarı")
        return value


class WebhookCreated(BaseModel):
    webhook: Webhook
    secret: str


@router.get("")
def list_webhooks(principal: Manager, request: Annotated[PageRequest, Depends()]) -> Page[Webhook]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(Webhook))
            .execute(
                f"SELECT {COLUMNS} FROM webhook_endpoint{page_sql()}",  # noqa: S608
                request.parameters,
            )
            .fetchall()
        )
    return request.page(rows)


@router.post("", status_code=201)
def create_webhook(body: WebhookCreate, principal: Manager, request: Request) -> WebhookCreated:
    box: SecretBox = request.app.state.webhook_secrets
    secret = f"whsec_{secrets.token_urlsafe(32)}"
    with principal.transaction() as connection:
        # Aynı anda eklenen iki hedef sınırı birlikte aşamasın.
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"webhook:{principal.tenant_id}"],
        )
        count = connection.execute("SELECT count(*) FROM webhook_endpoint").fetchone()
        if count is not None and count[0] >= MAX_ENDPOINTS:
            raise ApiError(409, "INVALID_STATE", f"En çok {MAX_ENDPOINTS} hedef tanımlanabilir.")
        webhook = (
            connection.cursor(row_factory=class_row(Webhook))
            .execute(
                "INSERT INTO webhook_endpoint"  # noqa: S608
                " (tenant_id, url, secret_ciphertext, subscribed_events)"
                f" VALUES (%s, %s, %s, %s) RETURNING {COLUMNS}",
                [principal.tenant_id, body.url, box.seal(secret), body.subscribed_events],
            )
            .fetchone()
        )
        assert webhook is not None  # noqa: S101
        # Adres, sorgusunda gizli değer taşıyabilir; kayda yazılmaz.
        metadata = {"events": list(body.subscribed_events)}
        principal.audit(connection, "webhook.created", "webhook", webhook.id, metadata)
    return WebhookCreated(webhook=webhook, secret=secret)


@router.delete("/{webhook_id}", status_code=204)
def delete_webhook(webhook_id: UUID, principal: Manager) -> None:
    """Bekleyen teslimatlar ve teslimat geçmişi de silinir."""
    with principal.transaction() as connection:
        deleted = connection.execute("DELETE FROM webhook_endpoint WHERE id = %s", [webhook_id])
        if deleted.rowcount == 0:
            raise not_found()
        principal.audit(connection, "webhook.deleted", "webhook", webhook_id)


@router.get("/{webhook_id}/deliveries")
def list_webhook_deliveries(
    webhook_id: UUID, principal: Manager, request: Annotated[PageRequest, Depends()]
) -> Page[WebhookDelivery]:
    with principal.transaction() as connection:
        known = connection.execute("SELECT FROM webhook_endpoint WHERE id = %s", [webhook_id])
        if known.fetchone() is None:
            raise not_found()
        rows = (
            connection.cursor(row_factory=class_row(WebhookDelivery))
            .execute(
                "SELECT id, event_id, event_type, attempt, status, http_status, error,"  # noqa: S608
                f" next_retry_at, created_at FROM {DELIVERIES}"
                f"{page_sql('endpoint_id = %(endpoint)s')}",
                request.parameters | {"endpoint": webhook_id},
            )
            .fetchall()
        )
    return request.page(rows)
