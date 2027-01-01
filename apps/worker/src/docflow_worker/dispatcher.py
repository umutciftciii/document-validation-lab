"""Outbox göndericisi: `python -m docflow_worker.dispatcher`.

Bekleyen işleri ve vadesi gelen webhook denemelerini kuyruğa koyar; kuyrukta kaybolan veya
worker'ı ölen işi yeniden gönderir. Bütün
tenant'ları görür, bu yüzden belge açan worker'dan ayrı süreçte ve yalnızca outbox ile iş
kilitlerini okuyabilen `docflow_dispatcher` rolüyle çalışır.

Teslim en az bir kezdir: fazladan mesajı worker'daki iş kilidi etkisiz kılar.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

import dramatiq
import psycopg
from docflow_core.logs import configure_logging
from docflow_core.queue import WEBHOOK_ACTOR, WEBHOOK_QUEUE, make_broker, send
from docflow_core.settings import DispatcherSettings

logger = logging.getLogger(__name__)

ACTOR = "process_document"
INTERVAL_SECONDS = 1
ERROR_INTERVAL_SECONDS = 5
BATCH = 100
ALIVE = Path("/tmp/dispatcher-alive")  # noqa: S108
ALIVE_SECONDS = 30

NEW = """
SELECT o.id, o.tenant_id, (o.payload->>'job_id')::uuid, false
FROM outbox_event o
WHERE o.topic = 'job.queued' AND o.dispatched_at IS NULL
ORDER BY o.created_at LIMIT %(batch)s
FOR UPDATE OF o SKIP LOCKED
"""
# Kuyrukta bekleyen iş ile mesajı kaybolmuş iş ayırt edilemez; aralık her seferinde ikiye katlanır.
LOST = """
SELECT o.id, o.tenant_id, j.id, true
FROM processing_job j
JOIN outbox_event o ON o.topic = 'job.queued' AND o.payload->>'job_id' = j.id::text
WHERE (j.status = 'queued' AND o.dispatched_at < now()
        - make_interval(secs => least(3600, 30 * 2 ^ least(o.attempts - 1, 10))))
   OR (j.status = 'running' AND j.locked_until < now()
        AND o.dispatched_at < now() - interval '30 seconds')
LIMIT %(batch)s
FOR UPDATE OF o SKIP LOCKED
"""
# Mesajı kaybolan veya göndericisi ölen deneme beş dakika sonra yeniden gönderilir.
DUE = """
SELECT id, tenant_id FROM webhook_delivery
WHERE status = 'pending' AND next_retry_at <= now()
  AND (dispatched_at IS NULL OR dispatched_at < now() - interval '5 minutes')
  AND (locked_until IS NULL OR locked_until < now())
ORDER BY next_retry_at LIMIT %(batch)s
FOR UPDATE SKIP LOCKED
"""


def dispatch(connection: psycopg.Connection[Any], broker: dramatiq.Broker, query: str) -> int:
    """Önce kuyruğa, sonra veritabanına yazar: arada ölürse mesaj kaybolmaz, tekrar gider."""
    with connection.transaction():
        rows = connection.execute(query, {"batch": BATCH}).fetchall()
        for event_id, tenant_id, job_id, again in rows:
            send(broker, ACTOR, tenant_id, job_id)
            connection.execute(
                "UPDATE outbox_event SET dispatched_at = now(), attempts = attempts + 1"
                " WHERE id = %s",
                [event_id],
            )
            if again:
                logger.warning("iş yeniden gönderildi", extra={"job_id": str(job_id)})
    return len(rows)


def dispatch_webhooks(connection: psycopg.Connection[Any], broker: dramatiq.Broker) -> int:
    with connection.transaction():
        rows = connection.execute(DUE, {"batch": BATCH}).fetchall()
        for delivery_id, tenant_id in rows:
            send(broker, WEBHOOK_ACTOR, tenant_id, delivery_id, queue=WEBHOOK_QUEUE)
        connection.execute(
            "UPDATE webhook_delivery SET dispatched_at = now() WHERE id = ANY(%s)",
            [[row[0] for row in rows]],
        )
    return len(rows)


def run(settings: DispatcherSettings, stopped: threading.Event) -> None:
    broker = make_broker(settings)
    broker.declare_queue(WEBHOOK_QUEUE)
    url = settings.dispatcher_database_url.get_secret_value()
    while not stopped.is_set():
        try:
            with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
                while not stopped.is_set():
                    sent = (
                        dispatch(connection, broker, NEW)
                        + dispatch(connection, broker, LOST)
                        + dispatch_webhooks(connection, broker)
                    )
                    ALIVE.touch()
                    if sent < BATCH:
                        stopped.wait(INTERVAL_SECONDS)
        except Exception as error:
            logger.warning("gönderici bekliyor", extra={"error_type": type(error).__name__})
            stopped.wait(ERROR_INTERVAL_SECONDS)


def healthy() -> bool:
    return ALIVE.exists() and time.time() - ALIVE.stat().st_mtime < ALIVE_SECONDS


def main() -> int:
    if sys.argv[1:] == ["--health"]:
        return 0 if healthy() else 1
    settings = DispatcherSettings()
    configure_logging("dispatcher", settings.log_level)
    stopped = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopped.set())
    run(settings, stopped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
