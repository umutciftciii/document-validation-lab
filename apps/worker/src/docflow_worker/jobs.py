"""İşin veritabanındaki yaşamı: kilitle, ilerlet, bitir. Durumun tek kaynağı burasıdır (ADR-009).

Her yazma `runs` değerini denetler: kilidi süresi dolup başkasına geçen worker hiçbir şey yazamaz.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from docflow_contracts.types import DocumentSchema, Example, ValidatedExtraction
from docflow_core.db import tenant_transaction
from docflow_core.revisions import Revision, write_revision
from docflow_core.webhooks import emit
from psycopg.types.json import Jsonb

type Connection = psycopg.Connection[Any]

# Bir `attempt` içinde işin en çok kaç kez başlatılacağı.
MAX_RUNS = 3
# Adımın süre sınırına eklenen pay: indirme, kayıt ve süreç kapatma için.
LEASE_MARGIN_SECONDS = 60

# Biten adımın süresi. Adım başlamadan ölen veya yeniden başlayan iş için bir şey yazılmaz.
STAGE_MS = """stage_ms = CASE WHEN stage IS NULL OR stage_started_at IS NULL THEN stage_ms
  ELSE stage_ms || jsonb_build_object(stage,
    round(extract(epoch FROM clock_timestamp() - stage_started_at) * 1000)) END"""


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
    type_confirmed: bool
    request_id: UUID | None
    waited_ms: int


@dataclass(frozen=True)
class Outcome:
    """`page_count` sayfası olmayan dosyada (XML) None'dır."""

    page_count: int | None
    document_type: str
    schema_id: UUID
    result: ValidatedExtraction
    codes: list[str]
    versions: dict[str, str]
    layout: str | None = None


def claim(connection: Connection, tenant_id: UUID, job_id: UUID) -> Job | None:
    """İşi kilitler. İş bitmişse, başkasındaysa veya hakkı dolmuşsa None döner."""
    with tenant_transaction(connection, tenant_id):
        row = connection.execute(
            "SELECT j.document_id, j.runs, d.object_key, d.sha256, d.mime_type,"
            "  j.type_confirmed, j.request_id,"
            "  round(extract(epoch FROM now() - j.queued_at) * 1000)::bigint,"
            "  d.deleted_at IS NOT NULL OR d.expires_at <= now()"
            " FROM processing_job j JOIN document d ON d.id = j.document_id"
            " WHERE j.id = %s"
            "  AND (j.status = 'queued' OR (j.status = 'running' AND j.locked_until < now()))"
            " FOR UPDATE OF j SKIP LOCKED",
            [job_id],
        ).fetchone()
        if row is None:
            return None
        document_id, runs, *values, gone = row
        if gone:
            _close(connection, job_id, "cancelled", None)
            return None
        job = Job(job_id, tenant_id, document_id, runs + 1, *values)
        if runs >= MAX_RUNS:
            # Worker her seferinde öldü; hata yazacak fırsatı olmadı.
            _close(connection, job_id, "failed", "INTERNAL_ERROR")
            _finish_document(connection, job, "failed")
            return None
        connection.execute(
            "UPDATE processing_job SET status = 'running', runs = %s, stage = NULL,"
            " stage_started_at = NULL, stage_ms = '{}',"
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
            f"UPDATE processing_job SET {STAGE_MS}, stage = %s,"  # noqa: S608
            " stage_started_at = clock_timestamp(),"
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


def load_examples(connection: Connection, job: Job, schema_id: UUID) -> list[Example]:
    """Türün bütün sürümlerinin örnekleri: alan eklenince tanıtma baştan yapılmaz."""
    with tenant_transaction(connection, job.tenant_id):
        rows = connection.execute(
            "SELECT e.layout, e.answer, s.definition, c.definition FROM document_schema c"
            " JOIN document_schema s ON s.name = c.name"
            " JOIN schema_example e ON e.schema_version_id = s.id"
            " JOIN document d ON d.id = e.document_id"
            " WHERE c.id = %s AND d.deleted_at IS NULL AND d.expires_at > now()"
            " ORDER BY e.created_at DESC, e.id DESC",
            [schema_id],
        ).fetchall()
    return [
        carried(
            Example.model_validate({"layout": layout} | answer),
            DocumentSchema.model_validate(old),
            DocumentSchema.model_validate(new),
        )
        for layout, answer, old, new in rows
    ]


def carried(example: Example, old: DocumentSchema, new: DocumentSchema) -> Example:
    """Türü değişen alanın eski değeri yeni türde yazılmamıştır; örnekten çıkar."""
    kinds = {field.name: field.type for field in old.fields}
    columns = {table.name: {c.name: c.type for c in table.columns} for table in old.tables}
    fields = {f.name for f in new.fields if kinds.get(f.name) == f.type}
    # Eksik sütunlu satır modele o sütunu boş bırakmayı öğretirdi: tablo bütünüyle çıkar.
    tables = {
        table.name
        for table in new.tables
        if all(columns.get(table.name, {}).get(c.name) == c.type for c in table.columns)
    }
    return Example(
        layout=example.layout,
        fields={name: cell for name, cell in example.fields.items() if name in fields},
        tables={name: rows for name, rows in example.tables.items() if name in tables},
    )


def succeed(connection: Connection, job: Job, outcome: Outcome) -> dict[str, int]:
    """Sonucu, iş ve belge durumunu tek işlemde yazar; adım sürelerini döner."""
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        _write_result(connection, job, outcome)
        row = connection.execute(
            f"UPDATE processing_job SET {STAGE_MS}, versions = %s, stage = NULL"  # noqa: S608
            " WHERE id = %s RETURNING stage_ms",
            [Jsonb(outcome.versions), job.id],
        ).fetchone()
        _close(connection, job.id, "succeeded", None)
        connection.execute(
            "UPDATE document SET page_count = %s, document_type = %s WHERE id = %s",
            [outcome.page_count, outcome.document_type, job.document_id],
        )
        _finish_document(connection, job, "needs_review")
    return dict(row[0]) if row else {}


def _write_result(connection: Connection, job: Job, outcome: Outcome) -> None:
    last = connection.execute(
        "SELECT coalesce(max(revision), 0) FROM extraction WHERE document_id = %s",
        [job.document_id],
    ).fetchone()
    write_revision(
        connection,
        Revision(
            tenant_id=job.tenant_id,
            document_id=job.document_id,
            job_id=job.id,
            schema_version_id=outcome.schema_id,
            number=(last[0] if last else 0) + 1,
            codes=outcome.codes,
            layout=outcome.layout,
        ),
        outcome.result,
    )
    connection.execute(
        "INSERT INTO usage_event (tenant_id, document_id, pages, ocr_backend, extractor_backend)"
        " VALUES (%s, %s, %s, %s, %s)",
        [
            job.tenant_id,
            job.document_id,
            outcome.page_count or 0,
            outcome.versions["ocr"],
            outcome.versions["extractor"],
        ],
    )


def fail(connection: Connection, job: Job, error_code: str) -> None:
    """Kalıcı hata. `stage` hatanın hangi adımda çıktığını gösterir."""
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        connection.execute(
            f"UPDATE processing_job SET {STAGE_MS} WHERE id = %s",  # noqa: S608
            [job.id],
        )
        _close(connection, job.id, "failed", error_code)
        _finish_document(connection, job, "failed")


def release(connection: Connection, job: Job, error_code: str) -> bool:
    """Geçici hata: işi kuyruğa döndürür; sonra yeniden gönderilir. Hak bittiyse kapatır."""
    if job.run >= MAX_RUNS:
        fail(connection, job, error_code)
        return False
    with tenant_transaction(connection, job.tenant_id):
        _check_lease(connection, job)
        connection.execute(
            "UPDATE processing_job SET status = 'queued', stage = NULL, locked_until = NULL,"
            " queued_at = now() WHERE id = %s",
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


def _finish_document(connection: Connection, job: Job, status: str) -> None:
    _set_document(connection, job.document_id, status)
    emit(connection, job.tenant_id, job.document_id, job.id, status)


def _set_document(connection: Connection, document_id: UUID, status: str) -> None:
    connection.execute(
        "UPDATE document SET status = %s, updated_at = now() WHERE id = %s AND deleted_at IS NULL",
        [status, document_id],
    )
