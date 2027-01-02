"""Temizlikçi: `python -m docflow_worker.cleaner`.

`--after-restore`: veritabanı yedekten dönünce, öteki servisler açılmadan bir kez çalıştırılır.

Silinen veya saklama süresi dolan belgenin dosyalarını ve çıkarılan verisini kalıcı olarak siler.
Sırası gelenleri `docflow_dispatcher` rolüyle bulur, her belgeyi kendi tenant bağlamında siler.

Sıra veritabanındadır: yarıda kalan temizlik yeniden başlar ve tekrarı zararsızdır.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from docflow_core.db import tenant_transaction
from docflow_core.logs import configure_logging
from docflow_core.settings import CleanerSettings
from docflow_core.storage import ObjectStore, StorageUnavailable, document_prefix

from docflow_worker import leftovers

logger = logging.getLogger(__name__)

type Connection = psycopg.Connection[Any]

INTERVAL_SECONDS = 5
# Sahipsiz dosya, süresi geçen kayıt ve silme defteri denetimi; açılışta da yapılır.
LEFTOVERS_SECONDS = 3600
BATCH = 100
ALIVE = Path("/tmp/cleaner-alive")  # noqa: S108
# Bir belgenin dosyalarını silmek deponun süre sınırlarına kadar uzayabilir.
ALIVE_SECONDS = 300

# Kilidi süren worker sayfa görüntüsü yazıyor olabilir; kilit dolana kadar beklenir. Sıra
# rastgeledir: silinemeyen belgeler ötekilerin önünü kesmez.
DUE = """
SELECT d.tenant_id, d.id FROM document d
WHERE d.purged_at IS NULL AND (d.deleted_at IS NOT NULL OR d.expires_at <= now())
  AND NOT EXISTS (SELECT FROM processing_job j WHERE j.tenant_id = d.tenant_id
    AND j.document_id = d.id AND j.locked_until > now())
ORDER BY random() LIMIT %s
"""


def purge(connection: Connection, objects: ObjectStore, tenant_id: UUID, document_id: UUID) -> None:
    """Önce erişim kapanır, sonra dosyalar, en son kayıtlar silinir."""
    with tenant_transaction(connection, tenant_id):
        cancel_jobs(connection, document_id)
        expired = connection.execute(
            "UPDATE document SET deleted_at = now() WHERE id = %s AND deleted_at IS NULL",
            [document_id],
        ).rowcount
        if expired:
            audit(connection, tenant_id, "document.expired", document_id)
    leftovers.record_deletion(objects, tenant_id, document_id)
    objects.delete_prefix(document_prefix(tenant_id, document_id))
    with tenant_transaction(connection, tenant_id):
        for statement in (
            # Alanlar, düzeltme geçmişi ve teslimatlar bunlarla birlikte silinir.
            "DELETE FROM extraction WHERE document_id = %s",
            "DELETE FROM schema_example WHERE document_id = %s",
            "DELETE FROM webhook_event WHERE document_id = %s",
            "DELETE FROM idempotency_record WHERE response_body->>'document_id' = %s::text",
            "UPDATE document SET filename = '', sha256 = decode(repeat('00', 32), 'hex'),"
            " document_type = NULL, purged_at = now() WHERE id = %s",
        ):
            connection.execute(statement, [document_id])
        audit(connection, tenant_id, "document.purged", document_id)


def cancel_jobs(connection: Connection, document_id: UUID) -> None:
    connection.execute(
        "UPDATE processing_job SET status = 'cancelled', finished_at = now()"
        " WHERE document_id = %s AND status IN ('queued', 'running')",
        [document_id],
    )


def audit(connection: Connection, tenant_id: UUID, action: str, document_id: UUID) -> None:
    connection.execute(
        "INSERT INTO audit_event (tenant_id, actor_type, action, object_type, object_id)"
        " VALUES (%s, 'system', %s, 'document', %s)",
        [tenant_id, action, document_id],
    )


def sweep(finder: Connection, connection: Connection, objects: ObjectStore) -> int:
    """Sırası gelen belgeleri siler; silinenlerin sayısını döner."""
    done = 0
    for tenant_id, document_id in finder.execute(DUE, [BATCH]).fetchall():
        ALIVE.touch()
        extra = {"document_id": str(document_id)}
        try:
            purge(connection, objects, tenant_id, document_id)
        except (StorageUnavailable, psycopg.OperationalError):
            raise  # öteki belgeler de silinemez; beklenip yeniden denenir
        except Exception as error:
            logger.exception("belge silinemedi", extra=extra | {"error_type": type(error).__name__})
        else:
            done += 1
            logger.info("belge kalıcı olarak silindi", extra=extra)
    return done


def run(settings: CleanerSettings, stopped: threading.Event) -> None:
    objects = ObjectStore(settings)
    finder_url = settings.dispatcher_database_url.get_secret_value()
    url = settings.database_url.get_secret_value()
    checked: float | None = None
    while not stopped.is_set():
        try:
            with (
                psycopg.connect(finder_url, autocommit=True, connect_timeout=5) as finder,
                psycopg.connect(url, autocommit=True, connect_timeout=5) as connection,
            ):
                while not stopped.is_set():
                    done = sweep(finder, connection, objects)
                    if checked is None or time.monotonic() - checked > LEFTOVERS_SECONDS:
                        leftovers.remove_expired_records(finder, connection)
                        leftovers.remove_orphans(finder, objects)
                        leftovers.trim_ledger(objects)
                        checked = time.monotonic()
                    ALIVE.touch()
                    if done < BATCH:
                        stopped.wait(INTERVAL_SECONDS)
        except Exception as error:
            logger.warning("temizlikçi bekliyor", extra={"error_type": type(error).__name__})
            stopped.wait(INTERVAL_SECONDS)


def healthy() -> bool:
    return ALIVE.exists() and time.time() - ALIVE.stat().st_mtime < ALIVE_SECONDS


def main() -> int:
    if sys.argv[1:] == ["--health"]:
        return 0 if healthy() else 1
    settings = CleanerSettings()
    configure_logging("cleaner", settings.log_level)
    if sys.argv[1:] == ["--after-restore"]:
        url = settings.database_url.get_secret_value()
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
            count = leftovers.delete_again(connection, ObjectStore(settings))
        logger.info("yedekten dönen silinmiş belgeler işaretlendi", extra={"count": count})
        return 0
    stopped = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopped.set())
    run(settings, stopped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
