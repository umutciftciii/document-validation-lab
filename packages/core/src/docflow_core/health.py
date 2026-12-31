"""Bağımlılık denetimleri. Hata ayrıntısı yanıta konmaz, yalnızca türü loglanır."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import psycopg
import redis

from docflow_core.settings import Settings
from docflow_core.storage import make_client

logger = logging.getLogger(__name__)

CheckResult = Literal["ok", "unavailable"]
Check = Callable[[], None]
TIMEOUT_SECONDS = 2


def check_postgres(settings: Settings) -> None:
    with psycopg.connect(
        settings.database_url.get_secret_value(),
        connect_timeout=TIMEOUT_SECONDS,
        options=f"-c statement_timeout={TIMEOUT_SECONDS * 1000}",
    ) as connection:
        connection.execute("SELECT 1")


def check_queue(settings: Settings) -> None:
    with redis.Redis.from_url(
        settings.queue_url.get_secret_value(),
        socket_connect_timeout=TIMEOUT_SECONDS,
        socket_timeout=TIMEOUT_SECONDS,
    ) as client:
        client.ping()


def check_object_storage(settings: Settings) -> None:
    client = make_client(settings, timeout=TIMEOUT_SECONDS, attempts=1)
    try:
        client.head_bucket(Bucket=settings.s3_bucket)
    finally:
        client.close()


def run_checks(checks: Mapping[str, Check]) -> dict[str, CheckResult]:
    def run(name: str, check: Check) -> CheckResult:
        try:
            check()
        except Exception as error:
            logger.warning(
                "bağımlılık yanıt vermiyor",
                extra={"dependency": name, "error_type": type(error).__name__},
            )
            return "unavailable"
        return "ok"

    with ThreadPoolExecutor(max_workers=len(checks)) as pool:
        futures = {name: pool.submit(run, name, check) for name, check in checks.items()}
        return {name: future.result() for name, future in futures.items()}
