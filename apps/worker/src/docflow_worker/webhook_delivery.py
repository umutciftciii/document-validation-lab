"""Tek teslimat denemesi: kilitle, imzala, gönder, sonucu yaz.

Teslim en az bir kezdir: istek gidip sonucu yazılamadıysa aynı `event_id` ile yeniden gider.
Alıcı tekrarları bu kimlikle ayıklar.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from docflow_core.db import tenant_transaction
from docflow_core.secret_box import SecretBox
from docflow_core.settings import WebhookSettings
from psycopg.rows import class_row

from docflow_worker.webhook_http import Result, post

logger = logging.getLogger(__name__)

type Connection = psycopg.Connection[Any]

MAX_ATTEMPTS = 5
# Ad çözme, bağlantı ve isteğin sınırlarının toplamından uzundur.
LEASE_SECONDS = 120


@dataclass(frozen=True)
class Delivery:
    id: UUID
    tenant_id: UUID
    endpoint_id: UUID
    event_id: UUID
    attempt: int
    url: str
    secret_ciphertext: bytes
    previous_secret_ciphertext: bytes | None
    type: str
    created_at: datetime
    flow_id: UUID
    document_id: UUID
    job_id: UUID


def deliver(settings: WebhookSettings, box: SecretBox, tenant_id: UUID, delivery_id: UUID) -> None:
    url = settings.database_url.get_secret_value()
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
        delivery = claim(connection, tenant_id, delivery_id)
    if delivery is None:
        return
    body = payload(delivery, settings.public_api_url)
    sealed = (delivery.secret_ciphertext, delivery.previous_secret_ciphertext)
    secrets = [box.open(secret) for secret in sealed if secret is not None]
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DocFlow-Webhook/1",
        "X-DocFlow-Event-Id": str(delivery.event_id),
        **signature(body, secrets, int(time.time())),
    }
    result = post(delivery.url, body, headers, private_hosts=settings.allowed_private_hosts)
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
        status = record(connection, delivery, result)
    # Adres yazılmaz: sorgusunda gizli değer olabilir.
    logger.info(
        "webhook denemesi",
        extra={
            "delivery_id": str(delivery.id),
            "attempt": delivery.attempt,
            "status": status,
            "http_status": result.status,
            "error_code": result.error,
        },
    )


def claim(connection: Connection, tenant_id: UUID, delivery_id: UUID) -> Delivery | None:
    """Denemeyi kilitler. Bitmiş, silinmiş, vadesi gelmemiş veya başkasındaki denemede None."""
    with tenant_transaction(connection, tenant_id):
        locked = connection.execute(
            "UPDATE webhook_delivery SET locked_until = now() + make_interval(secs => %s)"
            " WHERE id = %s AND status = 'pending' AND next_retry_at <= now()"
            " AND (locked_until IS NULL OR locked_until < now())",
            [LEASE_SECONDS, delivery_id],
        )
        if locked.rowcount == 0:
            return None
        return (
            connection.cursor(row_factory=class_row(Delivery))
            .execute(
                "SELECT d.id, d.tenant_id, d.endpoint_id, d.event_id, d.attempt, w.url,"
                " w.secret_ciphertext, CASE WHEN w.previous_secret_expires_at > now()"
                " THEN w.previous_secret_ciphertext END AS previous_secret_ciphertext,"
                " e.type, e.created_at, o.flow_id, e.document_id, e.job_id"
                " FROM webhook_delivery d JOIN webhook_endpoint w ON w.id = d.endpoint_id"
                " JOIN webhook_event e ON e.id = d.event_id"
                " JOIN document o ON o.id = e.document_id WHERE d.id = %s",
                [delivery_id],
            )
            .fetchone()
        )


def payload(delivery: Delivery, api_url: str) -> bytes:
    """Aynı olayın gövdesi her denemede aynıdır; çıkarılan veri taşımaz."""
    created_at = delivery.created_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    body = {
        "event_id": str(delivery.event_id),
        "type": delivery.type,
        "created_at": created_at,
        "tenant_id": str(delivery.tenant_id),
        "flow_id": str(delivery.flow_id),
        "document_id": str(delivery.document_id),
        "job_id": str(delivery.job_id),
        "status": delivery.type.removeprefix("document."),
        "result_url": f"{api_url.rstrip('/')}/v1/documents/{delivery.document_id}/result",
    }
    return json.dumps(body, separators=(",", ":")).encode()


def signature(body: bytes, secrets: list[str], timestamp: int) -> dict[str, str]:
    """Anahtar yenilenirken iki imza virgülle ayrılır; alıcı birinin tutmasını yeterli sayar."""
    signed = f"{timestamp}.".encode() + body
    digests = [hmac.new(key.encode(), signed, hashlib.sha256).hexdigest() for key in secrets]
    return {
        "X-DocFlow-Timestamp": str(timestamp),
        "X-DocFlow-Signature": ",".join(f"v1={digest}" for digest in digests),
    }


def outcome(result: Result, attempt: int) -> str:
    """Yönlendirme ve 4xx alıcının ayarıyla ilgilidir; yinelemek düzeltmez (429 hariç)."""
    if result.status is not None and 200 <= result.status < 300:
        return "delivered"
    permanent = result.error == "address_not_allowed" or (
        result.status is not None and result.status < 500 and result.status != 429
    )
    return "dead" if permanent or attempt >= MAX_ATTEMPTS else "failed"


def delay_seconds(attempt: int) -> float:
    """1, 5, 25 ve 125 dakika; aynı anda düşen teslimatlar aynı anda dönmesin diye ±%20."""
    return float(60 * 5 ** (attempt - 1) * random.uniform(0.8, 1.2))  # noqa: S311


def record(connection: Connection, delivery: Delivery, result: Result) -> str:
    status = outcome(result, delivery.attempt)
    with tenant_transaction(connection, delivery.tenant_id):
        changed = connection.execute(
            "UPDATE webhook_delivery SET status = %s, http_status = %s, error = %s,"
            " next_retry_at = NULL, locked_until = NULL WHERE id = %s AND status = 'pending'",
            [status, result.status, result.error, delivery.id],
        )
        if changed.rowcount and status == "failed":
            connection.execute(
                "INSERT INTO webhook_delivery"
                " (tenant_id, endpoint_id, event_id, attempt, next_retry_at)"
                " VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s))",
                [
                    delivery.tenant_id,
                    delivery.endpoint_id,
                    delivery.event_id,
                    delivery.attempt + 1,
                    delay_seconds(delivery.attempt),
                ],
            )
    return status
