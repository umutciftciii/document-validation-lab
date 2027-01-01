"""Kuyruk bağlantısı. Dramatiq'e bağımlı kod burada ve worker girişinde kalır (ADR-008).

Kuyruk yalnızca kimlik taşır; işin durumu PostgreSQL'dedir (ADR-009). Teslim en az bir kezdir.
"""

from __future__ import annotations

from uuid import UUID

import dramatiq
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import AgeLimit, Middleware, Retries, TimeLimit

from docflow_core.settings import QueueSettings

QUEUE = "documents"
WEBHOOK_QUEUE = "webhooks"
WEBHOOK_ACTOR = "deliver_webhook"
NAMESPACE = "docflow:queue"
HEARTBEAT_TIMEOUT_MS = 60_000
# Ölen worker'ın işini geri koyan bakım, her komutta bu olasılıkla (milyonda) çalışır.
# Varsayılan 1000, tek worker'lı kurulumda dakikalarca gecikme demektir.
MAINTENANCE_CHANCE = 100_000
TIME_LIMIT_MS = 600_000


class Broker(RedisBroker):
    def close(self) -> None:
        """Dramatiq'in kendi `close` işlevi bağlantıları açık bırakır."""
        super().close()
        self.client.connection_pool.disconnect()


def make_broker(
    settings: QueueSettings,
    *extra: Middleware,
    queue: str = QUEUE,
    namespace: str = NAMESPACE,
    heartbeat_timeout_ms: int = HEARTBEAT_TIMEOUT_MS,
) -> Broker:
    broker = Broker(  # type: ignore[no-untyped-call]
        url=settings.queue_url.get_secret_value(),
        namespace=namespace,
        heartbeat_timeout=heartbeat_timeout_ms,
        maintenance_chance=MAINTENANCE_CHANCE,
        middleware=[
            AgeLimit(),
            TimeLimit(time_limit=TIME_LIMIT_MS),
            Retries(max_retries=3, min_backoff=5_000, max_backoff=300_000),
            *extra,
        ],
    )
    broker.declare_queue(queue)
    return broker


def send(broker: dramatiq.Broker, actor: str, *identifiers: UUID, queue: str = QUEUE) -> None:
    broker.enqueue(
        dramatiq.Message(
            queue_name=queue,
            actor_name=actor,
            args=tuple(str(i) for i in identifiers),
            kwargs={},
            options={},
        )
    )
