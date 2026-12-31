"""İşin veritabanındaki yaşamı: kilitle, ilerlet, bitir. Durumun tek kaynağı burasıdır (ADR-009).

Her yazma `runs` değerini denetler: kilidi süresi dolup başkasına geçen worker hiçbir şey yazamaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from docflow_core.db import tenant_transaction
from psycopg.types.json import Jsonb

type Connection = psycopg.Connection[Any]

# Bir `attempt` içinde işin en çok kaç kez başlatılacağı.
MAX_RUNS = 3
# Adımın süre sınırına eklenen pay: indirme, kayıt ve süreç kapatma için.
LEASE_MARGIN_SECONDS = 60


class LostLease(Exception):
    """İş bu arada başka bir worker'a geçti, iptal edildi veya bitti."""


@dataclass(frozen=True)
class Job:
    id: UUID
    tenant_id: UUID
    document_id: UUID
    run: int
    object_key: str
    sha256: bytes


def claim(connection: Connection, tenant_id: UUID, job_id: UUID) -> Job | None:
    """İşi kilitler. İş bitmişse, başkasındaysa veya hakkı dolmuşsa None döner."""
    with tenant_transaction(connection, tenant_id):
        row = connection.execute(
            "SELECT j.document_id, j.runs, d.object_key, d.sha256,"
            "  d.deleted_at IS NOT NULL OR d.expires_at <= now()"
            " FROM processing_job j JOIN document d ON d.id = j.document_id"
            " WHERE j.id = %s"
            "  AND (j.status = 'queued' OR (j.status = 'running' AND j.locked_until < now()))"
            " FOR UPDATE OF j SKIP LOCKED",
            [job_id],
        ).fetchone()
        if row is None:
            return None
        document_id, runs, object_key, sha256, gone = row
        if gone:
            _close(connection, job_id, "cancelled", None)
            return None
        job = Job(job_id, tenant_id, document_id, runs + 1, object_key, sha256)
        if runs >= MAX_RUNS:
            # Worker her seferinde öldü; hata yazacak fırsatı olmadı.
            _close(connection, job_id, "failed", "INTERNAL_ERROR")
            _set_document(connection, document_id, "failed")
            return None
        connection.execute(
            "UPDATE processing_job SET status = 'running', runs = %s, stage = NULL,"
            " started_at = coalesce(started_at, now()),"
            " locked_until = now() + make_interval(secs => %s) WHERE id = %s",
            [job.run, LEASE_MARGIN_SECONDS, job_id],
        )
        _set_document(connection, document_id, "processing")
        return job


def enter_stage(connection: Connection, job: Job, stage: str, limit_seconds: float) -> None:
    """Adımı yazar ve kilidi adımın süre sınırını aşacak kadar uzatır."""
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        connection.execute(
            "UPDATE processing_job SET stage = %s,"
            " locked_until = now() + make_interval(secs => %s) WHERE id = %s",
            [stage, limit_seconds + LEASE_MARGIN_SECONDS, job.id],
        )


def succeed(connection: Connection, job: Job, page_count: int, versions: dict[str, Any]) -> None:
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        connection.execute(
            "UPDATE processing_job SET versions = %s, stage = NULL WHERE id = %s",
            [Jsonb(versions), job.id],
        )
        _close(connection, job.id, "succeeded", None)
        connection.execute(
            "UPDATE document SET page_count = %s WHERE id = %s", [page_count, job.document_id]
        )
        _set_document(connection, job.document_id, "needs_review")


def fail(connection: Connection, job: Job, error_code: str) -> None:
    """Kalıcı hata. `stage` hatanın hangi adımda çıktığını gösterir."""
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        _close(connection, job.id, "failed", error_code)
        _set_document(connection, job.document_id, "failed")


def release(connection: Connection, job: Job, error_code: str) -> bool:
    """Geçici hata: işi kuyruğa döndürür; sonra yeniden gönderilir. Hak bittiyse kapatır."""
    if job.run >= MAX_RUNS:
        fail(connection, job, error_code)
        return False
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        connection.execute(
            "UPDATE processing_job SET status = 'queued', stage = NULL, locked_until = NULL"
            " WHERE id = %s",
            [job.id],
        )
    return True


def _check_lease(connection: Connection, job: Job) -> None:
    row = connection.execute(
        "SELECT 1 FROM processing_job WHERE id = %s AND status = 'running' AND runs = %s"
        " FOR UPDATE",
        [job.id, job.run],
    ).fetchone()
    if row is None:
        raise LostLease


def _close(connection: Connection, job_id: UUID, status: str, error_code: str | None) -> None:
    connection.execute(
        "UPDATE processing_job SET status = %s, error_code = %s, locked_until = NULL,"
        " finished_at = now() WHERE id = %s",
        [status, error_code, job_id],
    )


def _set_document(connection: Connection, document_id: UUID, status: str) -> None:
    connection.execute(
        "UPDATE document SET status = %s, updated_at = now() WHERE id = %s AND deleted_at IS NULL",
        [status, document_id],
    )
