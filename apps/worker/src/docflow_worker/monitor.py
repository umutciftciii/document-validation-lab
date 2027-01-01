"""İzleyici: `python -m docflow_worker.monitor`.

Kuyruğu, hataları, geciken silmeleri ve servisleri ölçer; sonucu yalnızca iç ağdaki 9100
portunda Prometheus biçiminde yayımlar ve eşik aşılınca alarm loglar. Bütün tenant'ları sayar
ama hiçbirini adıyla yazmaz; içerik sütunlarını okuyamayan `docflow_dispatcher` rolünü kullanır.
"""

from __future__ import annotations

import json
import logging
import shutil
import signal
import sys
import threading
import time
from collections import Counter, deque
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

import psycopg
import redis
from docflow_core.logs import configure_logging
from docflow_core.settings import MonitorSettings
from prometheus_client import CollectorRegistry, Gauge, start_http_server
from prometheus_client.parser import text_string_to_metric_families

from docflow_worker.alarms import RULES, SYSTEM_ERRORS, Alarms, Sample
from docflow_worker.heartbeat import connect, count_alive

logger = logging.getLogger(__name__)

PORT = 9100
INTERVAL_SECONDS = 15
REMINDER_SECONDS = 3600
ERROR_WINDOW_SECONDS = 300
ALIVE = Path("/tmp/monitor-alive")  # noqa: S108
ALIVE_SECONDS = 90

WAITING = """
SELECT count(*) FILTER (WHERE status = 'queued'), count(*) FILTER (WHERE status = 'running'),
  coalesce(extract(epoch FROM now() - min(queued_at) FILTER (
    WHERE status = 'queued' OR locked_until < now())), 0)::float
FROM processing_job WHERE status IN ('queued', 'running')
"""
FINISHED = """
SELECT status, coalesce(error_code, ''), count(*) FROM processing_job
WHERE finished_at > now() - interval '1 hour' GROUP BY 1, 2
"""
STAGES = """
SELECT s.key, avg(s.value::float) / 1000, max(s.value::float) / 1000
FROM processing_job j, jsonb_each_text(j.stage_ms) s
WHERE j.finished_at > now() - interval '1 hour' GROUP BY 1
"""
PURGE = """
SELECT count(*) FROM document WHERE purged_at IS NULL
  AND least(deleted_at, expires_at) < now() - interval '1 hour'
"""
WEBHOOKS = """
SELECT count(*) FILTER (
    WHERE status = 'pending' AND next_retry_at < now() - interval '15 minutes'),
  count(*) FILTER (WHERE status = 'dead' AND created_at > now() - interval '1 hour')
FROM webhook_delivery
"""

# Vekil ayarı iç ağ adreslerine uygulanmaz.
opener = build_opener(ProxyHandler({}))


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.up = self.gauge("up", "Servis yanıt veriyor mu", "service")
        self.alive = self.gauge("workers", "Nabız veren süreç sayısı", "service")
        self.jobs = self.gauge("jobs", "Bitmemiş işler", "status")
        self.oldest = self.gauge("oldest_waiting_seconds", "En eski bekleyen işin yaşı")
        self.finished = self.gauge(
            "jobs_finished_last_hour", "Son bir saatte biten işler", "status", "error_code"
        )
        self.stage = self.gauge(
            "stage_seconds_last_hour", "Son bir saatteki adım süresi", "stage", "statistic"
        )
        self.purge = self.gauge("deletions_overdue", "Bir saatten çok geciken silmeler")
        self.webhooks = self.gauge("webhooks", "Geciken ve vazgeçilen bildirimler", "state")
        self.disk = self.gauge("disk_free_ratio", "Diskteki boş alanın oranı")
        self.alarm = self.gauge("alarm", "Açık alarm için 1", "name")

    def gauge(self, name: str, description: str, *labels: str) -> Gauge:
        return Gauge(f"docflow_{name}", description, labels, registry=self.registry)


class Monitor:
    def __init__(self, settings: MonitorSettings) -> None:
        self.settings = settings
        self.metrics = Metrics()
        self.alarms = Alarms()
        self.errors: deque[tuple[float, float]] = deque()
        self.reminded = time.monotonic()

    def round(self) -> None:
        values: dict[str, Any] = {"database_up": False}
        values |= self.check_api()
        for name, measure in (("queue", self.measure_queue), ("postgres", self.measure_database)):
            try:
                values |= measure()
            except (redis.RedisError, psycopg.Error) as error:
                logger.warning(
                    "ölçülemedi", extra={"target": name, "error_type": type(error).__name__}
                )
        usage = shutil.disk_usage("/")
        values["disk_free_ratio"] = usage.free / usage.total
        sample = Sample(**values)
        self.publish(sample)
        self.report(sample)

    def check_api(self) -> dict[str, Any]:
        """Depo ve kuyruk durumunu API'nin gözünden alır; izleyicide depo anahtarı yoktur."""
        try:
            try:
                with opener.open(f"{self.settings.api_url}/readyz", timeout=10) as response:
                    checks = json.load(response)["checks"]
            except HTTPError as error:
                checks = json.load(error)["checks"]  # zorunlu bağımlılık yokken 503
            return {
                "api_up": True,
                "queue_up": checks["queue"] == "ok",
                "storage_up": checks["object_storage"] == "ok",
                "api_errors": self.count_api_errors(),
            }
        except (OSError, HTTPException, ValueError, KeyError) as error:
            logger.warning(
                "ölçülemedi", extra={"target": "api", "error_type": type(error).__name__}
            )
            return {"api_up": False}

    def count_api_errors(self) -> int:
        """Son beş dakikadaki 5xx sayısı. API yeniden başlayınca sayacı sıfırlanır."""
        with opener.open(self.settings.api_metrics_url, timeout=5) as response:
            families = text_string_to_metric_families(response.read().decode())
            total = sum(
                sample.value
                for family in families
                for sample in family.samples
                if sample.name == "docflow_http_requests_total"
                and sample.labels["status"].startswith("5")
            )
        now = time.monotonic()
        if self.errors and total < self.errors[-1][1]:
            self.errors.clear()
            self.errors.append((now, 0))
        self.errors.append((now, total))
        while self.errors[0][0] < now - ERROR_WINDOW_SECONDS:
            self.errors.popleft()
        return int(total - self.errors[0][1])

    def measure_queue(self) -> dict[str, Any]:
        with connect(self.settings) as client:
            alive = count_alive(client)
        for service in ("worker", "webhooks"):
            self.metrics.alive.labels(service).set(alive[service])
        return {"workers": alive["worker"], "webhook_workers": alive["webhooks"]}

    def measure_database(self) -> dict[str, Any]:
        url = self.settings.dispatcher_database_url.get_secret_value()
        options = "-c statement_timeout=10000"
        with psycopg.connect(url, autocommit=True, connect_timeout=5, options=options) as db:
            queued, running, oldest = db.execute(WAITING).fetchall()[0]
            finished = db.execute(FINISHED).fetchall()
            stages = db.execute(STAGES).fetchall()
            ((overdue,),) = db.execute(PURGE).fetchall()
            ((late, dead),) = db.execute(WEBHOOKS).fetchall()
        metrics = self.metrics
        metrics.jobs.labels("queued").set(queued)
        metrics.jobs.labels("running").set(running)
        metrics.oldest.set(oldest)
        metrics.finished.clear()
        errors: Counter[str] = Counter()
        for status, code, count in finished:
            metrics.finished.labels(status, code).set(count)
            errors[code] += count
        metrics.stage.clear()
        for stage, average, longest in stages:
            metrics.stage.labels(stage, "avg").set(average)
            metrics.stage.labels(stage, "max").set(longest)
        metrics.purge.set(overdue)
        metrics.webhooks.labels("overdue").set(late)
        metrics.webhooks.labels("dead_last_hour").set(dead)
        return {
            "database_up": True,
            "oldest_waiting_seconds": oldest,
            "system_errors": sum(errors[code] for code in SYSTEM_ERRORS),
            "purge_overdue": overdue,
            "webhooks_overdue": late,
        }

    def publish(self, sample: Sample) -> None:
        for service, up in (
            ("api", sample.api_up),
            ("postgres", sample.database_up),
            ("queue", sample.queue_up),
            ("object_storage", sample.storage_up),
        ):
            if up is not None:
                self.metrics.up.labels(service).set(up)
        if sample.disk_free_ratio is not None:
            self.metrics.disk.set(sample.disk_free_ratio)

    def report(self, sample: Sample) -> None:
        opened, closed = self.alarms.update(sample)
        for name in RULES:
            self.metrics.alarm.labels(name).set(name in self.alarms.open)
        for name in opened:
            logger.error("alarm açıldı", extra={"alarm": name})
        for name in closed:
            logger.info("alarm kapandı", extra={"alarm": name})
        if time.monotonic() - self.reminded > REMINDER_SECONDS:
            self.reminded = time.monotonic()
            for name in sorted(self.alarms.open):
                logger.error("alarm sürüyor", extra={"alarm": name})


def healthy() -> bool:
    return ALIVE.exists() and time.time() - ALIVE.stat().st_mtime < ALIVE_SECONDS


def main() -> int:
    if sys.argv[1:] == ["--health"]:
        return 0 if healthy() else 1
    settings = MonitorSettings()
    configure_logging("monitor", settings.log_level)
    stopped = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopped.set())
    monitor = Monitor(settings)
    start_http_server(PORT, registry=monitor.metrics.registry)
    while not stopped.is_set():
        try:
            monitor.round()
        except Exception:
            logger.exception("ölçüm turu yarıda kaldı")
        else:
            ALIVE.touch()
        stopped.wait(INTERVAL_SECONDS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
