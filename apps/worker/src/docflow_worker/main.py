"""Worker girişi: `dramatiq docflow_worker.main`."""

from __future__ import annotations

import logging
from uuid import UUID

import dramatiq
from docflow_core.logs import configure_logging
from docflow_core.queue import QUEUE, make_broker
from docflow_core.settings import get_settings
from docflow_core.storage import ObjectStore

from docflow_worker import pipeline
from docflow_worker.backends import make_layers
from docflow_worker.dispatcher import ACTOR
from docflow_worker.heartbeat import Heartbeat, connect

settings = get_settings()
configure_logging("worker", settings.log_level)
logger = logging.getLogger(__name__)

broker = make_broker(settings, Heartbeat(settings, "worker"))
dramatiq.set_broker(broker)
objects = ObjectStore(settings)
layers = make_layers(settings)


# Yeniden denemeyi Dramatiq değil veritabanı yönetir; sayaç worker ölse de korunur (ADR-008).
# Süre sınırı bütün adımların sınırlarının toplamından uzundur.
@dramatiq.actor(queue_name=QUEUE, actor_name=ACTOR, max_retries=0, time_limit=15 * 60 * 1000)
def process_document(tenant_id: str, job_id: str) -> None:
    pipeline.process(settings, objects, layers, UUID(tenant_id), UUID(job_id))


@dramatiq.actor(queue_name=QUEUE, actor_name="probe", max_retries=0)
def probe(identifier: str) -> None:
    """Kuyruktan worker'a giden yolu sınar; iş verisi taşımaz."""
    probe_id = UUID(identifier)
    with connect(settings) as client:
        client.set(f"docflow:probe:{probe_id}", "done", ex=300)
    logger.info("deneme işi tamamlandı", extra={"probe_id": str(probe_id)})
