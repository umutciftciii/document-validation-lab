"""Belge yükleme, liste ve durum: `/v1/documents`.

Dosya burada açılmaz veya çözümlenmez; yalnızca boyutu, imzası ve özeti hesaplanır.
"""

import hashlib
import json
import logging
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, BinaryIO, Literal
from uuid import UUID, uuid4

import psycopg
from docflow_core.storage import ObjectStore, StorageUnavailable, original_key
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from docflow_api.access import EVERYONE, MANAGERS, Access, Connection, Principal
from docflow_api.errors import ApiError, invalid, not_found, unavailable
from docflow_api.pagination import Item, Page, PageRequest, page_sql

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/documents")
Reader = Annotated[Principal, Depends(Access("documents:read", EVERYONE))]
Writer = Annotated[Principal, Depends(Access("documents:write", EVERYONE - {"viewer"}))]
Remover = Annotated[Principal, Depends(Access("documents:write", MANAGERS))]

MAX_FILE_BYTES = 15 * 1024 * 1024
# Dosyanın yanındaki alan ve multipart sınırları için pay.
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024
UPLOADS_PER_MINUTE = 120
# Bir belge için en çok kaç kez iş açılacağı.
MAX_ATTEMPTS = 10
ENDPOINT = "POST /v1/documents"
SIGNATURES = {
    b"%PDF-": "application/pdf",
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}
# XML bildirimi olmayan e-Fatura dosyaları da vardır; onları UBL ad alanı tanıtır.
XML_HEAD = 4096
BOM = b"\xef\xbb\xbf"
UBL = b"urn:oasis:names:specification:ubl:"
# Tarayıcının veya istemcinin türü bilmediği durumlar; karar yine imzaya göredir.
UNDECLARED = {"", "application/octet-stream"}
ALIASES = {
    "image/jpg": "image/jpeg",
    "application/x-pdf": "application/pdf",
    "text/xml": "application/xml",
}

type DocumentStatus = Literal[
    "queued", "processing", "needs_review", "approved", "rejected", "failed"
]
type JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class Job(BaseModel):
    id: UUID
    attempt: int
    status: JobStatus
    stage: str | None
    error_code: str | None
    started_at: datetime | None
    finished_at: datetime | None


class Document(Item):
    flow_id: UUID
    filename: str
    mime_type: str
    byte_size: int
    page_count: int | None
    status: DocumentStatus
    document_type: str | None
    revision: int | None
    latest_job: Job
    updated_at: datetime
    expires_at: datetime | None


class DocumentAccepted(BaseModel):
    document_id: UUID
    job_id: UUID
    status: Literal["queued"] = "queued"


SELECT = """
SELECT id, flow_id, filename, mime_type, byte_size, page_count, status, document_type,
  created_at, updated_at, nullif(expires_at, 'infinity') AS expires_at,
  (SELECT max(e.revision) FROM extraction e WHERE e.document_id = document.id) AS revision,
  (SELECT to_jsonb(j) FROM processing_job j WHERE j.document_id = document.id
   ORDER BY j.attempt DESC LIMIT 1) AS latest_job
FROM document
"""


@dataclass(frozen=True)
class Upload:
    file: BinaryIO
    filename: str
    mime_type: str
    byte_size: int
    sha256: bytes
    flow_id: UUID

    @property
    def request_hash(self) -> bytes:
        parts = [str(self.flow_id), self.filename, self.sha256.hex()]
        return hashlib.sha256(json.dumps(parts).encode()).digest()


def clean_filename(name: str) -> str:
    """Yalnızca gösterim içindir; dosya yolu veya nesne anahtarı olarak kullanılmaz."""
    name = unicodedata.normalize("NFC", name.replace("\\", "/").rpartition("/")[2])
    # Kontrol ve yön değiştirme karakterleri adı olduğundan farklı gösterebilir.
    name = "".join(c for c in name if unicodedata.category(c) not in {"Cc", "Cf", "Cs"}).strip()
    return name[:255] or "belge"


def signature(head: bytes) -> str | None:
    text = head.removeprefix(BOM).lstrip()
    if text.startswith(b"<?xml") or (text.startswith(b"<") and UBL in text):
        return "application/xml"
    return next((m for s, m in SIGNATURES.items() if head.startswith(s)), None)


def inspect(part: UploadFile, flow_id: UUID) -> Upload:
    file = part.file
    size = file.seek(0, 2)
    if size > MAX_FILE_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", "Dosya 15 MB sınırını aşıyor.")
    if size == 0:
        raise invalid("Dosya boş.")
    file.seek(0)
    mime_type = signature(file.read(XML_HEAD))
    declared = (part.content_type or "").partition(";")[0].strip().lower()
    if mime_type is None:
        raise ApiError(
            422, "DOCUMENT_UNSUPPORTED", "Yalnızca PDF, JPEG, PNG ve e-Fatura XML'i desteklenir."
        )
    if declared not in UNDECLARED and ALIASES.get(declared, declared) != mime_type:
        raise ApiError(422, "DOCUMENT_UNSUPPORTED", "Dosya türü içeriğiyle uyuşmuyor.")
    file.seek(0)
    digest = hashlib.sha256()
    while chunk := file.read(1024 * 1024):
        digest.update(chunk)
    file.seek(0)
    name = clean_filename(part.filename or "")
    return Upload(file, name, mime_type, size, digest.digest(), flow_id)


async def read_form(request: Request) -> AsyncIterator[tuple[UploadFile, UUID]]:
    """Uçta `Access`ten sonra bildirilir: kimliği doğrulanmayan isteğin gövdesi saklanmaz."""
    try:
        form = await request.form(max_files=1, max_fields=1, max_part_size=1024)
    except HTTPException as error:
        if error.status_code == 413:
            raise
        raise invalid("Form okunamadı.") from error
    try:
        file, flow_id = form.get("file"), form.get("flow_id")
        if len(form) != 2 or not isinstance(file, UploadFile) or not isinstance(flow_id, str):
            raise invalid("`file` ve `flow_id` zorunludur; başka alan kabul edilmez.")
        try:
            identifier = UUID(flow_id)
        except ValueError as error:
            raise invalid("`flow_id` geçersiz.") from error
        yield file, identifier
    finally:
        await form.close()


def previous_response(
    connection: Connection, key: str, request_hash: bytes
) -> DocumentAccepted | None:
    row = connection.execute(
        "SELECT request_hash, response_body FROM idempotency_record"
        " WHERE endpoint = %s AND key = %s AND expires_at > now()",
        [ENDPOINT, key],
    ).fetchone()
    if row is None:
        return None
    if row[0] != request_hash:
        raise ApiError(
            409, "IDEMPOTENCY_KEY_REUSED", "Bu Idempotency-Key farklı bir içerikle kullanılmış."
        )
    return DocumentAccepted.model_validate(row[1])


def check_flow_and_rate(connection: Connection, flow_id: UUID) -> None:
    flow = connection.execute("SELECT status FROM flow WHERE id = %s", [flow_id]).fetchone()
    if flow is None:
        raise not_found()
    if flow[0] != "active":
        raise ApiError(409, "INVALID_STATE", "Arşivlenmiş Flow yeni belge kabul etmez.")
    # Sayım veritabanındadır: kuyruk kapalıyken de yükleme kabul edilir ve sınır geçerlidir.
    recent = connection.execute(
        "SELECT count(*) FROM document WHERE created_at > now() - interval '1 minute'"
    ).fetchone()
    if recent is not None and recent[0] >= UPLOADS_PER_MINUTE:
        raise ApiError(
            429,
            "RATE_LIMITED",
            "Dakikalık yükleme sınırı aşıldı. Daha sonra yeniden deneyin.",
            headers={"Retry-After": "60"},
        )


def enqueue(
    connection: Connection,
    principal: Principal,
    accepted: DocumentAccepted,
    attempt: int,
    *,
    type_confirmed: bool,
) -> None:
    connection.execute(
        "INSERT INTO processing_job"
        " (id, tenant_id, document_id, attempt, type_confirmed, request_id)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        [
            accepted.job_id,
            principal.tenant_id,
            accepted.document_id,
            attempt,
            type_confirmed,
            principal.request_id,
        ],
    )
    connection.execute(
        "INSERT INTO outbox_event (tenant_id, topic, payload) VALUES (%s, 'job.queued', %s)",
        [principal.tenant_id, Jsonb({"job_id": str(accepted.job_id)})],
    )


def enqueue_again(
    connection: Connection, principal: Principal, document_id: UUID, *, type_confirmed: bool
) -> DocumentAccepted:
    """Belgeyi yeniden sıraya koyar. Belge satırı çağıranda kilitlidir.

    Kişinin tür hakkındaki kararı sonraki denemelerde de geçerlidir.
    """
    last = connection.execute(
        "SELECT attempt, type_confirmed FROM processing_job WHERE document_id = %s"
        " ORDER BY attempt DESC LIMIT 1",
        [document_id],
    ).fetchone()
    if last is None:
        raise RuntimeError("belgenin işi yok")
    attempt = last[0] + 1
    if attempt > MAX_ATTEMPTS:
        raise ApiError(409, "INVALID_STATE", "Belge için deneme hakkı kalmadı.")
    accepted = DocumentAccepted(document_id=document_id, job_id=uuid4())
    confirmed = type_confirmed or last[1]
    enqueue(connection, principal, accepted, attempt, type_confirmed=confirmed)
    connection.execute(
        "UPDATE document SET status = 'queued', updated_at = now() WHERE id = %s", [document_id]
    )
    return accepted


def lock_document(connection: Connection, document_id: UUID) -> DocumentStatus:
    """Aynı belgeye eşzamanlı istekler burada sıraya girer."""
    require_document(connection, document_id)
    row = connection.execute(
        "SELECT status FROM document WHERE id = %s FOR UPDATE", [document_id]
    ).fetchone()
    if row is None:
        raise not_found()
    status: DocumentStatus = row[0]
    return status


def record(
    principal: Principal, upload: Upload, key: str, accepted: DocumentAccepted, object_key: str
) -> DocumentAccepted | None:
    """Belge, iş, outbox ve idempotency kaydını tek işlemde yazar.

    Aynı anahtarla eşzamanlı gelen istek önce yazdıysa hiçbir şey yazmaz, onun yanıtını döner.
    """
    with principal.transaction() as connection:
        connection.execute(
            "DELETE FROM idempotency_record"
            " WHERE endpoint = %s AND key = %s AND expires_at <= now()",
            [ENDPOINT, key],
        )
        claimed = connection.execute(
            "INSERT INTO idempotency_record (tenant_id, endpoint, key, request_hash,"
            " response_status, response_body, expires_at)"
            " VALUES (%s, %s, %s, %s, 202, %s, now() + interval '24 hours')"
            " ON CONFLICT DO NOTHING",
            [
                principal.tenant_id,
                ENDPOINT,
                key,
                upload.request_hash,
                Jsonb(accepted.model_dump(mode="json")),
            ],
        ).rowcount
        if not claimed:
            previous = previous_response(connection, key, upload.request_hash)
            if previous is None:
                raise unavailable()  # öteki kayıt bu arada silinmiş; istemci yeniden dener
            return previous
        connection.execute(
            "INSERT INTO document (id, tenant_id, flow_id, filename, mime_type, byte_size, sha256,"
            " object_key, expires_at)"
            " SELECT %s, t.id, f.id, %s, %s, %s, %s, %s, now() + make_interval(days =>"
            "   least(f.retention_days, t.retention_default_days))"
            " FROM flow f JOIN tenant t ON t.id = f.tenant_id WHERE f.id = %s",
            [
                accepted.document_id,
                upload.filename,
                upload.mime_type,
                upload.byte_size,
                upload.sha256,
                object_key,
                upload.flow_id,
            ],
        )
        enqueue(connection, principal, accepted, 1, type_confirmed=False)
        principal.audit(
            connection,
            "document.created",
            "document",
            accepted.document_id,
            {"mime_type": upload.mime_type, "byte_size": upload.byte_size},
        )
    return None


@router.post("", status_code=202)
def create_document(
    principal: Writer,
    form: Annotated[tuple[UploadFile, UUID], Depends(read_form)],
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
    request: Request,
    response: Response,
) -> DocumentAccepted:
    upload = inspect(*form)
    with principal.transaction() as connection:
        previous = previous_response(connection, key, upload.request_hash)
        if previous is None:
            check_flow_and_rate(connection, upload.flow_id)
    if previous is None:
        accepted = DocumentAccepted(document_id=uuid4(), job_id=uuid4())
        previous = store(request.app.state.object_store, principal, upload, key, accepted)
        if previous is None:
            return accepted
    response.headers["Idempotent-Replayed"] = "true"
    return previous


def store(
    objects: ObjectStore,
    principal: Principal,
    upload: Upload,
    key: str,
    accepted: DocumentAccepted,
) -> DocumentAccepted | None:
    """Önce nesne, sonra kayıt yazılır: kaydı olan her belgenin dosyası vardır."""
    object_key = original_key(principal.tenant_id, accepted.document_id)
    try:
        objects.put(object_key, upload.file, upload.mime_type)
        previous = record(principal, upload, key, accepted, object_key)
    except StorageUnavailable as error:
        # Yanıtı kaybolan yazma tamamlanmış olabilir.
        discard(objects, object_key)
        raise unavailable() from error
    except psycopg.OperationalError:
        # İşlem tamamlanmış olabilir; silersek kayıtlı belgenin dosyasını yok ederiz.
        logger.warning("sahipsiz nesne kalmış olabilir", extra={"object_key": object_key})
        raise
    except Exception:
        discard(objects, object_key)
        raise
    if previous is not None:
        discard(objects, object_key)
    return previous


def discard(objects: ObjectStore, object_key: str) -> None:
    try:
        objects.delete(object_key)
    except StorageUnavailable:
        logger.warning("sahipsiz nesne silinemedi", extra={"object_key": object_key})


@router.get("")
def list_documents(
    principal: Reader,
    page: Annotated[PageRequest, Depends()],
    status: Annotated[list[DocumentStatus] | None, Query()] = None,
    flow_id: UUID | None = None,
) -> Page[Document]:
    conditions = ["deleted_at IS NULL", "expires_at > now()"]
    parameters: dict[str, Any] = dict(page.parameters)
    if status:
        conditions.append("status = ANY(%(status)s)")
        parameters["status"] = status
    if flow_id is not None:
        conditions.append("flow_id = %(flow_id)s")
        parameters["flow_id"] = flow_id
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(Document))
            .execute(SELECT + page_sql(*conditions), parameters)
            .fetchall()
        )
    return page.page(rows)


def gone() -> ApiError:
    return ApiError(410, "DOCUMENT_GONE", "Belge silindi veya saklama süresi doldu.")


def require_document(connection: Connection, document_id: UUID) -> Document:
    """Belgeye bağlı her uç buradan geçer: yok veya başkasının ise 404, silinmişse 410."""
    state = connection.execute(
        "SELECT deleted_at IS NOT NULL OR expires_at <= now() FROM document WHERE id = %s",
        [document_id],
    ).fetchone()
    if state is None:
        raise not_found()
    if state[0]:
        raise gone()
    document = (
        connection.cursor(row_factory=class_row(Document))
        .execute(SELECT + " WHERE id = %s", [document_id])
        .fetchone()
    )
    if document is None:
        raise not_found()
    return document


@router.get("/{document_id}")
def get_document(document_id: UUID, principal: Reader) -> Document:
    with principal.transaction() as connection:
        return require_document(connection, document_id)


@router.post("/{document_id}/retry", status_code=202)
def retry_document(document_id: UUID, principal: Writer) -> DocumentAccepted:
    with principal.transaction() as connection:
        if lock_document(connection, document_id) != "failed":
            raise ApiError(409, "INVALID_STATE", "Yalnızca işlenemeyen belge yeniden denenir.")
        accepted = enqueue_again(connection, principal, document_id, type_confirmed=False)
        principal.audit(connection, "document.retried", "document", document_id, {})
    return accepted


@router.delete("/{document_id}", status_code=202)
def delete_document(document_id: UUID, principal: Remover) -> Response:
    """Erişim hemen kapanır; dosyaları ve çıkarılan veriyi temizlikçi siler."""
    with principal.transaction() as connection:
        require_document(connection, document_id)
        # Worker da önce işi, sonra belgeyi kilitler. Kilit süresi durur: temizlikçi onu bekler.
        connection.execute(
            "UPDATE processing_job SET status = 'cancelled', finished_at = now()"
            " WHERE document_id = %s AND status IN ('queued', 'running')",
            [document_id],
        )
        deleted = connection.execute(
            "UPDATE document SET deleted_at = now() WHERE id = %s AND deleted_at IS NULL",
            [document_id],
        ).rowcount
        if not deleted:
            raise gone()
        principal.audit(connection, "document.deleted", "document", document_id)
    return Response(status_code=202)
