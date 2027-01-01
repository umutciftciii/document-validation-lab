"""Belge silmenin dışında kalanlar: sahipsiz dosyalar, süresi geçen kayıtlar, silme defteri.

Silme defteri, silinen belgenin yalnızca kimliğini nesne deposunda tutar. Veritabanı eski bir
yedekten dönerse silinmiş belgeler bu deftere bakılarak yeniden silinir.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any
from uuid import UUID

import psycopg
from docflow_core.db import tenant_transaction
from docflow_core.storage import ObjectStore, document_prefix

logger = logging.getLogger(__name__)

type Connection = psycopg.Connection[Any]
type Owner = tuple[UUID, UUID]

LEDGER = "deleted/"
# Yedekler bundan kısa süre saklanmalıdır; yoksa silinmiş belge yedekten geri gelebilir.
LEDGER_DAYS = 90
# Dosya kayıttan önce yazılır; yeni dosyanın kaydı henüz görünmeyebilir.
ORPHAN_AGE = timedelta(hours=1)
# Yanlış veya boş bir veritabanına bağlanılırsa bütün dosyalar sahipsiz görünür.
FEW_ORPHANS = 20

OUTBOX = """
DELETE FROM outbox_event o
WHERE o.dispatched_at < now() - interval '7 days' AND NOT EXISTS (
  SELECT FROM processing_job j
  WHERE j.id::text = o.payload->>'job_id' AND j.status IN ('queued', 'running'))
"""


def owner_of(key: str) -> Owner | None:
    """`<tenant>/<belge>/...` anahtarının sahibi; başka biçimdeki anahtara dokunulmaz."""
    parts = key.split("/")
    if len(parts) < 3:
        return None
    try:
        owner = UUID(parts[0]), UUID(parts[1])
    except ValueError:
        return None
    return owner if key.startswith(document_prefix(*owner)) else None


def remove_orphans(finder: Connection, objects: ObjectStore) -> int:
    """Kaydı olmayan veya kaydı kalıcı silinmiş belgenin dosyalarını siler."""
    newest: dict[Owner, datetime] = {}
    for key, modified in objects.walk(""):
        if (owner := owner_of(key)) is not None:
            newest[owner] = max(modified, newest.get(owner, modified))
    limit = datetime.now(UTC) - ORPHAN_AGE
    old = [owner for owner, modified in newest.items() if modified < limit]
    rows = finder.execute(
        "SELECT tenant_id, id FROM document WHERE id = ANY(%s) AND purged_at IS NULL",
        [[document_id for _, document_id in old]],
    )
    known = set(rows.fetchall())
    orphans = [owner for owner in old if owner not in known]
    if len(orphans) > max(FEW_ORPHANS, len(known)):
        logger.error("sahipsiz dosya sayısı şüpheli; silinmedi", extra={"count": len(orphans)})
        return 0
    for owner in orphans:
        objects.delete_prefix(document_prefix(*owner))
        logger.warning("sahipsiz dosya silindi", extra={"document_id": str(owner[1])})
    return len(orphans)


def remove_expired_records(finder: Connection, connection: Connection) -> None:
    for (tenant_id,) in finder.execute("SELECT id FROM tenant").fetchall():
        with tenant_transaction(connection, tenant_id):
            connection.execute("DELETE FROM idempotency_record WHERE expires_at <= now()")
            connection.execute("DELETE FROM session WHERE expires_at <= now()")
    finder.execute(OUTBOX)


def record_deletion(objects: ObjectStore, tenant_id: UUID, document_id: UUID) -> None:
    objects.put(f"{LEDGER}{tenant_id}/{document_id}", BytesIO(b""), "application/octet-stream")


def trim_ledger(objects: ObjectStore) -> None:
    limit = datetime.now(UTC) - timedelta(days=LEDGER_DAYS)
    for key, modified in objects.walk(LEDGER):
        if modified < limit:
            objects.delete(key)


def delete_again(connection: Connection, objects: ObjectStore) -> int:
    """Yedekten dönen veritabanında, silme defterindeki belgeleri yeniden siler."""
    found = 0
    for key, _ in objects.walk(LEDGER):
        tenant_id, document_id = (UUID(part) for part in key.removeprefix(LEDGER).split("/"))
        with tenant_transaction(connection, tenant_id):
            found += connection.execute(
                "UPDATE document SET deleted_at = coalesce(deleted_at, now())"
                " WHERE id = %s AND purged_at IS NULL",
                [document_id],
            ).rowcount
    return found
