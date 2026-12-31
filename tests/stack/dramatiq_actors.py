"""test_dramatiq.py'nin worker'ı. Her olayı Valkey listesine yazar."""

from __future__ import annotations

import os
import time

import dramatiq
import redis
from docflow_core.queue import QUEUE, make_broker
from docflow_core.settings import get_settings
from dramatiq.middleware import CurrentMessage, TimeLimitExceeded

HEARTBEAT_TIMEOUT_MS = 5_000

settings = get_settings()
namespace = os.environ["TEST_NAMESPACE"]
broker = make_broker(
    settings,
    CurrentMessage(),
    namespace=namespace,
    heartbeat_timeout_ms=HEARTBEAT_TIMEOUT_MS,
)
dramatiq.set_broker(broker)
events = redis.Redis.from_url(settings.queue_url.get_secret_value())


def emit(event: str) -> None:
    events.rpush(f"{namespace}:events", f"{event}@{time.time()}")


@dramatiq.actor(queue_name=QUEUE)
def hold(name: str, seconds: float) -> None:
    message = CurrentMessage.get_current_message()
    assert message is not None
    emit(f"start:{name}:retries={message.options.get('retries', 0)}")
    time.sleep(seconds)
    emit(f"end:{name}")


@dramatiq.actor(queue_name=QUEUE, time_limit=1_000, max_retries=0)
def overrun(name: str, seconds: float, *, blocking: bool) -> None:
    emit(f"start:{name}")
    try:
        if blocking:
            time.sleep(seconds)  # C çağrısı; PDFium ve OCR kütüphaneleri de böyledir
        else:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                time.sleep(0.01)
    except TimeLimitExceeded:
        emit(f"interrupted:{name}")
        raise
    emit(f"end:{name}")
