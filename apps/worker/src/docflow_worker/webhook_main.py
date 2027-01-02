"""Webhook göndericisinin girişi: `dramatiq docflow_worker.webhook_main`.

İnternete çıkan süreç budur. Belge açan worker'dan ayrıdır; nesne deposuna erişimi yoktur.
"""

from __future__ import annotations

from uuid import UUID

import dramatiq
from docflow_core.logs import configure_logging
from docflow_core.queue import WEBHOOK_ACTOR, WEBHOOK_QUEUE, make_broker
from docflow_core.secret_box import SecretBox
from docflow_core.settings import WebhookSettings

from docflow_worker import webhook_delivery
from docflow_worker.heartbeat import Heartbeat

settings = WebhookSettings()
configure_logging("webhooks", settings.log_level)
box = SecretBox(settings.webhook_key, "DOCFLOW_WEBHOOK_KEY")
broker = make_broker(settings, Heartbeat(settings, "webhooks"), queue=WEBHOOK_QUEUE)
dramatiq.set_broker(broker)


# Yeniden denemeyi veritabanındaki kayıt yönetir (ADR-009).
@dramatiq.actor(queue_name=WEBHOOK_QUEUE, actor_name=WEBHOOK_ACTOR, max_retries=0)
def deliver_webhook(tenant_id: str, delivery_id: str) -> None:
    webhook_delivery.deliver(settings, box, UUID(tenant_id), UUID(delivery_id))
