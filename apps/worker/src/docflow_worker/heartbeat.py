"""Worker'ın yaşadığını gösteren, süresi dolan Valkey anahtarı."""

from __future__ import annotations

import logging
import socket
import threading
from collections import Counter
from typing import Any

import redis
from docflow_core.settings import QueueSettings
from dramatiq.middleware import Middleware

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 5
TTL_SECONDS = 20


def key() -> str:
    return f"docflow:worker:{socket.gethostname()}"


def connect(settings: QueueSettings) -> redis.Redis:
    return redis.Redis.from_url(
        settings.queue_url.get_secret_value(), socket_connect_timeout=2, socket_timeout=2
    )


def count_alive(client: redis.Redis) -> Counter[str]:
    """Servis adına göre yaşayan süreç sayısı."""
    keys = list(client.scan_iter("docflow:worker:*", count=1000))
    values: list[Any] = client.mget(keys) if keys else []
    return Counter(value.decode() for value in values if value is not None)


class Heartbeat(Middleware):
    def __init__(self, settings: QueueSettings, service: str) -> None:
        self.service = service
        self.client = connect(settings)
        self.stopped = threading.Event()

    def after_worker_boot(self, broker: Any, worker: Any) -> None:
        threading.Thread(target=self._run, name="heartbeat", daemon=True).start()

    def before_worker_shutdown(self, broker: Any, worker: Any) -> None:
        self.stopped.set()

    def _run(self) -> None:
        while not self.stopped.is_set():
            try:
                self.client.set(key(), self.service, ex=TTL_SECONDS)
            except redis.RedisError as error:
                logger.warning("kuyruğa ulaşılamıyor", extra={"error_type": type(error).__name__})
            self.stopped.wait(INTERVAL_SECONDS)
