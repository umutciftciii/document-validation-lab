"""Worker girişi: `dramatiq docflow_worker.main`. Belge işleme S1-2'de eklenir."""

from __future__ import annotations

import logging
from uuid import UUID

import dramatiq
from docflow_core.logs import configure_logging
from docflow_core.queue import QUEUE, make_broker
from docflow_core.settings import get_settings

from docflow_worker.heartbeat import Heartbeat, connect

settings = get_settings()
configure_logging("worker", settings.log_level)
logger = logging.getLogger(__name__)

broker = make_broker(settings, Heartbeat(settings))
dramatiq.set_broker(broker)


@dramatiq.actor(queue_name=QUEUE, actor_name="probe", max_retries=0)
def probe(identifier: str) -> None:
    """Kuyruktan worker'a giden yolu sınar; iş verisi taşımaz."""
    probe_id = UUID(identifier)
    with connect(settings) as client:
        client.set(f"docflow:probe:{probe_id}", "done", ex=300)
    logger.info("deneme işi tamamlandı", extra={"probe_id": str(probe_id)})
