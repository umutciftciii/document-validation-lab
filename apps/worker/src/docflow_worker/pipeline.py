"""İşin adımları. Sınıflandırma, çıkarım ve doğrulama S1-3'te buraya eklenir."""

from __future__ import annotations

import hashlib
import logging
from importlib.metadata import version
from tempfile import TemporaryFile
from uuid import UUID

import psycopg
from docflow_core.settings import Settings
from docflow_core.storage import ObjectStore, StorageUnavailable

from docflow_worker import jobs
from docflow_worker.errors import DocumentError
from docflow_worker.isolation import INSPECT, run_isolated

logger = logging.getLogger(__name__)

PREPROCESS_SECONDS = 30


def process(settings: Settings, objects: ObjectStore, tenant_id: UUID, job_id: UUID) -> None:
    url = settings.database_url.get_secret_value()
    with psycopg.connect(url, autocommit=True, connect_timeout=5) as connection:
        job = jobs.claim(connection, tenant_id, job_id)
        if job is None:
            logger.info("iş atlandı", extra={"job_id": str(job_id)})
            return
        try:
            execute(connection, objects, job)
        except jobs.LostLease:
            logger.warning(
                "iş kilidi kaybedildi; sonuç yazılmadı",
                extra={"job_id": str(job_id), "run": job.run},
            )


def execute(connection: jobs.Connection, objects: ObjectStore, job: jobs.Job) -> None:
    extra = {"job_id": str(job.id), "run": job.run}
    try:
        run(connection, objects, job)
    except DocumentError as error:
        jobs.fail(connection, job, error.code)
        logger.info("belge işlenemedi", extra=extra | {"error_code": error.code})
    except (jobs.LostLease, psycopg.OperationalError):
        raise  # veritabanı kesilirse kilit süresi dolunca iş yeniden gönderilir
    except Exception as error:
        code = "SERVICE_UNAVAILABLE" if isinstance(error, StorageUnavailable) else "INTERNAL_ERROR"
        again = jobs.release(connection, job, code)
        logger.warning(
            "iş yarıda kaldı",
            extra=extra | {"error_type": type(error).__name__, "will_retry": again},
        )
    else:
        logger.info("iş tamamlandı", extra=extra)


def run(connection: jobs.Connection, objects: ObjectStore, job: jobs.Job) -> None:
    with TemporaryFile() as file:
        jobs.enter_stage(connection, job, "preprocessing", PREPROCESS_SECONDS)
        objects.download(job.object_key, file)
        file.seek(0)
        digest = hashlib.sha256()
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
        if digest.digest() != job.sha256:
            raise RuntimeError("depodaki dosya yüklenen dosya değil")
        result = run_isolated(INSPECT, file, PREPROCESS_SECONDS)
    versions = {"preprocessing": {"pypdfium2": version("pypdfium2")}}
    jobs.succeed(connection, job, int(result["page_count"]), versions)
