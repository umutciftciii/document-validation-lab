"""İşin adımları. Katmanların sırasını yalnızca burası bilir (ADR-010)."""

from __future__ import annotations

import hashlib
import logging
from io import BytesIO
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID

import psycopg
from docflow_contracts.layers import (
    ExtractionInvalid,
    LayerUnavailable,
    SourceFile,
    StructuredReading,
)
from docflow_contracts.types import DocumentText, ValidatedExtraction
from docflow_core.settings import Settings
from docflow_core.storage import ObjectStore, StorageUnavailable, page_key

from docflow_worker import jobs
from docflow_worker.backends import Layers
from docflow_worker.errors import DocumentError
from docflow_worker.isolation import INSPECT, run_isolated
from docflow_worker.layers.extraction.hybrid import layout_text
from docflow_worker.layers.extraction.reading import Reading

logger = logging.getLogger(__name__)

PREPROCESS_SECONDS = 30
# Kilit süresi için; uygulama kendi sınırını bundan kısa tutar.
LAYER_SECONDS = 60
CLASSIFY_SECONDS = 150
STRUCTURED_SECONDS = 60
OCR_SECONDS = 180  # metin katmanı, ardından görüntüler
EXTRACT_SECONDS = 480


def process(
    settings: Settings, objects: ObjectStore, layers: Layers, tenant_id: UUID, job_id: UUID
) -> None:
    url = settings.database_url.get_secret_value()
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
        job = jobs.claim(connection, tenant_id, job_id)
        if job is None:
            logger.info("iş atlandı", extra={"job_id": str(job_id)})
            return
        try:
            execute(connection, objects, layers, job)
        except jobs.LostLease:
            logger.warning(
                "iş kilidi kaybedildi; sonuç yazılmadı",
                extra={"job_id": str(job_id), "run": job.run},
            )


def execute(
    connection: jobs.Connection, objects: ObjectStore, layers: Layers, job: jobs.Job
) -> None:
    extra = {
        "job_id": str(job.id),
        "document_id": str(job.document_id),
        "tenant_id": str(job.tenant_id),
        "request_id": str(job.request_id or ""),
        "run": job.run,
        "waited_ms": job.waited_ms,
    }
    try:
        stage_ms = run(connection, objects, layers, job)
    except DocumentError as error:
        jobs.fail(connection, job, error.code)
        logger.info("belge işlenemedi", extra=extra | {"error_code": error.code})
    except (jobs.LostLease, psycopg.OperationalError):
        raise  # veritabanı kesilirse kilit süresi dolunca iş yeniden gönderilir
    except Exception as error:
        code = (
            "SERVICE_UNAVAILABLE"
            if isinstance(error, (StorageUnavailable, LayerUnavailable))
            else "INTERNAL_ERROR"
        )
        again = jobs.release(connection, job, code)
        logger.warning(
            "iş yarıda kaldı",
            extra=extra | {"error_type": type(error).__name__, "will_retry": again},
        )
    else:
        logger.info("iş tamamlandı", extra=extra | {"stage_ms": stage_ms})


def render_pages(objects: ObjectStore, job: jobs.Job, content: BinaryIO) -> int:
    """Sayfa görüntülerini depoya yazar. Yeniden çalışırsa aynı anahtarların üzerine yazar."""
    with TemporaryFile() as output:
        sizes = run_isolated(INSPECT, content, output, PREPROCESS_SECONDS)["pages"]
        for number, size in enumerate(sizes, start=1):
            body = BytesIO(output.read(size))
            objects.put(page_key(job.tenant_id, job.document_id, number), body, "image/png")
    return len(sizes)


def run(
    connection: jobs.Connection, objects: ObjectStore, layers: Layers, job: jobs.Job
) -> dict[str, int]:
    schema_id, schema = jobs.load_schema(connection, job)
    with TemporaryFile() as content:
        jobs.enter_stage(connection, job, "preprocessing", PREPROCESS_SECONDS)
        objects.download(job.object_key, content)
        content.seek(0)
        digest = hashlib.sha256()
        while chunk := content.read(1024 * 1024):
            digest.update(chunk)
        if digest.digest() != job.sha256:
            raise RuntimeError("depodaki dosya yüklenen dosya değil")
        text, page_count = DocumentText(pages=[]), None
        reading: StructuredReading | None = None
        if job.mime_type == "application/xml":
            jobs.enter_stage(connection, job, "extracting", STRUCTURED_SECONDS)
            reading = layers.structured.read(content, schema)
        else:
            page_count = render_pages(objects, job, content)
            jobs.enter_stage(connection, job, "ocr", OCR_SECONDS)
            content.seek(0)
            text = layers.ocr.read(SourceFile(content, job.mime_type, job.sha256, page_count))

    known: str | None
    named = layers.classifier.types
    if job.type_confirmed:
        known = schema.document_type  # kişi belgeye baktı; sınıflandırıcıya sorulmaz
    elif reading is not None:
        known, named = reading.document_type, layers.structured.types
    else:
        jobs.enter_stage(connection, job, "classifying", CLASSIFY_SECONDS)
        known = layers.classifier.classify(text).document_type
    if known == "other" and schema.document_type not in named:
        known = None  # Flow'un türü de "other" içindedir; ayırt edilemez
    document_type = known or schema.document_type
    codes = [code.text for page in text.pages for code in page.codes]
    if document_type == schema.document_type:
        own_ids = jobs.load_own_ids(connection, job)
        try:
            if reading is not None:
                extraction = reading.extraction
            else:
                jobs.enter_stage(connection, job, "extracting", EXTRACT_SECONDS)
                examples = jobs.load_examples(connection, job, schema_id)
                extraction = layers.extractor.extract(text, schema, own_ids, examples)
            jobs.enter_stage(connection, job, "validating", LAYER_SECONDS)
            result = layers.validator.validate(extraction, schema, own_ids, codes)
        except ExtractionInvalid as error:
            raise DocumentError("EXTRACTION_INVALID") from error
        if known is None:
            reasons = [*result.reasons, "DOCUMENT_TYPE_UNCERTAIN"]
            result = result.model_copy(update={"reasons": reasons})
    else:
        # Şema bu türe ait değil: alan çıkarılmaz, kişi karar verir.
        result = ValidatedExtraction(
            fields={}, tables={}, reasons=["REVIEW_REQUIRED_BY_POLICY", "UNSUPPORTED_DOCUMENT_TYPE"]
        )
    versions = layers.versions if reading is None else layers.structured_versions
    return jobs.succeed(
        connection,
        job,
        jobs.Outcome(
            page_count,
            document_type,
            schema_id,
            result,
            codes,
            versions,
            layout_text(Reading(text)) if text.pages else None,
        ),
    )
