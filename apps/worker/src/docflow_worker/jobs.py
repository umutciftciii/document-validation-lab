"""İşin veritabanındaki yaşamı: kilitle, ilerlet, bitir. Durumun tek kaynağı burasıdır (ADR-009).

Her yazma `runs` değerini denetler: kilidi süresi dolup başkasına geçen worker hiçbir şey yazamaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from docflow_contracts.types import DocumentSchema, ValidatedExtraction, ValidatedField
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
    mime_type: str


@dataclass(frozen=True)
class Outcome:
    page_count: int
    document_type: str
    schema_id: UUID
    result: ValidatedExtraction
    versions: dict[str, str]


def claim(connection: Connection, tenant_id: UUID, job_id: UUID) -> Job | None:
    """İşi kilitler. İş bitmişse, başkasındaysa veya hakkı dolmuşsa None döner."""
    with tenant_transaction(connection, tenant_id):
        row = connection.execute(
            "SELECT j.document_id, j.runs, d.object_key, d.sha256, d.mime_type,"
            "  d.deleted_at IS NOT NULL OR d.expires_at <= now()"
            " FROM processing_job j JOIN document d ON d.id = j.document_id"
            " WHERE j.id = %s"
            "  AND (j.status = 'queued' OR (j.status = 'running' AND j.locked_until < now()))"
            " FOR UPDATE OF j SKIP LOCKED",
            [job_id],
        ).fetchone()
        if row is None:
            return None
        document_id, runs, object_key, sha256, mime_type, gone = row
        if gone:
            _close(connection, job_id, "cancelled", None)
            return None
        job = Job(job_id, tenant_id, document_id, runs + 1, object_key, sha256, mime_type)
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


def load_schema(connection: Connection, job: Job) -> tuple[UUID, DocumentSchema]:
    with tenant_transaction(connection, job.tenant_id):
        row = connection.execute(
            "SELECT s.id, s.definition FROM document d"
            " JOIN flow f ON f.id = d.flow_id"
            " JOIN document_schema s ON s.id = f.active_schema_version_id WHERE d.id = %s",
            [job.document_id],
        ).fetchone()
    if row is None:
        raise LostLease
    return row[0], DocumentSchema.model_validate(row[1])


def load_own_ids(connection: Connection, job: Job) -> frozenset[str]:
    """Çalışma alanının tanımladığı kendi vergi numaraları."""
    with tenant_transaction(connection, job.tenant_id):
        row = connection.execute("SELECT tax_ids FROM tenant").fetchone()
    return frozenset(row[0] if row else ())


def succeed(connection: Connection, job: Job, outcome: Outcome) -> None:
    """Sonucu, iş ve belge durumunu tek işlemde yazar."""
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        _write_result(connection, job, outcome)
        connection.execute(
            "UPDATE processing_job SET versions = %s, stage = NULL WHERE id = %s",
            [Jsonb(outcome.versions), job.id],
        )
        _close(connection, job.id, "succeeded", None)
        connection.execute(
            "UPDATE document SET page_count = %s, document_type = %s WHERE id = %s",
            [outcome.page_count, outcome.document_type, job.document_id],
        )
        _set_document(connection, job.document_id, "needs_review")


def _write_result(connection: Connection, job: Job, outcome: Outcome) -> None:
    result = outcome.result
    row = connection.execute(
        "INSERT INTO extraction (tenant_id, document_id, job_id, schema_version_id, revision,"
        " status, reasons, raw_output)"
        " SELECT %(tenant)s, %(document)s, %(job)s, %(schema)s, coalesce(max(revision), 0) + 1,"
        "  'needs_review', %(reasons)s, %(raw)s FROM extraction WHERE document_id = %(document)s"
        " RETURNING id",
        {
            "tenant": job.tenant_id,
            "document": job.document_id,
            "job": job.id,
            "schema": outcome.schema_id,
            "reasons": list(result.reasons),
            "raw": Jsonb({"unchecked_rules": result.unchecked_rules}),
        },
    ).fetchone()
    if row is None:
        raise RuntimeError("sonuç yazılamadı")
    fields = dict(result.fields)
    for table, rows in result.tables.items():
        for index, cells in enumerate(rows):
            fields |= {f"{table}[{index}].{name}": cell for name, cell in cells.items()}
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO extracted_field (tenant_id, extraction_id, path, value_type, value,"
            " raw_value, missing_reason, confidence, evidence_source, page, bbox, excerpt,"
            " validation) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [_field_row(job.tenant_id, row[0], path, cell) for path, cell in fields.items()],
        )
    connection.execute(
        "INSERT INTO usage_event (tenant_id, document_id, pages, ocr_backend, extractor_backend)"
        " VALUES (%s, %s, %s, %s, %s)",
        [
            job.tenant_id,
            job.document_id,
            outcome.page_count,
            outcome.versions["ocr"],
            outcome.versions["extractor"],
        ],
    )


def _field_row(tenant_id: UUID, extraction_id: UUID, path: str, cell: ValidatedField) -> list[Any]:
    field, evidence = cell.field, cell.field.evidence
    return [
        tenant_id,
        extraction_id,
        path,
        cell.value_type,
        None if field.value is None else Jsonb(field.value),
        field.raw_value,
        field.missing_reason,
        field.confidence,
        evidence and evidence.source,
        evidence and evidence.page,
        list(evidence.bbox) if evidence and evidence.bbox else None,
        evidence and evidence.excerpt,
        Jsonb({"passed": not cell.codes, "codes": cell.codes}),
    ]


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
