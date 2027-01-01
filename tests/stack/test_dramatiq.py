"""Dramatiq değerlendirmesi (ADR-008): worker ölünce, kapanınca ve iş uzayınca ne oluyor?"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import dramatiq
import pytest
import redis
from docflow_core.queue import QUEUE, make_broker

from .conftest import Stack, eventually

pytestmark = pytest.mark.stack

HERE = Path(__file__).parent


class Lab:
    """Kendi ad alanında, Compose dışında çalışan Dramatiq worker'ları."""

    def __init__(self, stack: Stack) -> None:
        self.namespace = f"docflow:test:{uuid4()}"
        self.settings = stack.settings
        self.broker = make_broker(stack.settings, namespace=self.namespace)
        self.client = redis.Redis.from_url(
            stack.settings.queue_url.get_secret_value(), decode_responses=True
        )
        self.processes: list[subprocess.Popen[bytes]] = []

    def start(self) -> subprocess.Popen[bytes]:
        settings = self.settings
        environment = os.environ | {
            "DOCFLOW_DATABASE_URL": settings.database_url.get_secret_value(),
            "DOCFLOW_QUEUE_URL": settings.queue_url.get_secret_value(),
            "DOCFLOW_S3_ENDPOINT_URL": settings.s3_endpoint_url,
            "DOCFLOW_S3_ACCESS_KEY": settings.s3_access_key.get_secret_value(),
            "DOCFLOW_S3_SECRET_KEY": settings.s3_secret_key.get_secret_value(),
            "DOCFLOW_S3_BUCKET": settings.s3_bucket,
            "TEST_NAMESPACE": self.namespace,
            "dramatiq_queue_prefetch": "1",
        }
        options = ["--processes", "1", "--threads", "1", "--worker-shutdown-timeout", "30000"]
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "dramatiq", "dramatiq_actors", "--path", str(HERE), *options],
            env=environment,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.processes.append(process)
        return process

    def send(self, actor: str, *args: object, **kwargs: object) -> None:
        message = dramatiq.Message[None](
            queue_name=QUEUE, actor_name=actor, args=args, kwargs=kwargs, options={}
        )
        self.broker.enqueue(message)

    def events(self) -> list[str]:
        raw = self.client.lrange(f"{self.namespace}:events", 0, -1)
        assert isinstance(raw, list)
        return [str(event).rsplit("@", 1)[0] for event in raw]

    def wait(self, event: str, timeout: float = 45) -> float:
        return eventually(lambda: event in self.events(), timeout, 0.1)

    def close(self) -> None:
        for process in self.processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        for key in self.client.scan_iter(f"{self.namespace}*"):
            self.client.delete(key)
        self.client.close()
        self.broker.close()


@pytest.fixture
def lab(stack: Stack) -> Iterator[Lab]:
    lab = Lab(stack)
    try:
        yield lab
    finally:
        lab.close()


def test_job_of_killed_worker_is_redelivered(lab: Lab) -> None:
    worker = lab.start()
    lab.send("hold", "a", 3)
    lab.wait("start:a:retries=0")
    os.killpg(worker.pid, signal.SIGKILL)
    lab.start()
    waited = eventually(lambda: lab.events().count("start:a:retries=0") == 2, 90, 0.1)
    print(f"yeniden teslim: {waited:.1f} sn (nabız sınırı 5 sn)")
    lab.wait("end:a")
    # Sayaç artmadı: worker'ı her seferinde öldüren iş sonsuza dek döner.
    # Deneme sınırı bu yüzden PostgreSQL'de tutulacak (S1-2).
    assert lab.events() == ["start:a:retries=0", "start:a:retries=0", "end:a"]


def test_graceful_stop_finishes_current_job(lab: Lab) -> None:
    worker = lab.start()
    lab.send("hold", "a", 3)
    lab.send("hold", "b", 0)
    lab.wait("start:a:retries=0")
    # Yalnızca ana sürece: sinyali çocuklara kendisi iletir. Çocuğa ikinci bir SIGTERM
    # ulaşırsa Dramatiq beklemeden kapanır ve iş yeniden teslime kalır.
    worker.send_signal(signal.SIGTERM)
    assert worker.wait(timeout=20) == 0
    assert lab.events() == ["start:a:retries=0", "end:a"]
    lab.start()
    lab.wait("end:b")
    assert lab.events().count("start:a:retries=0") == 1


def test_long_job_is_not_duplicated_and_jobs_do_not_overlap(lab: Lab) -> None:
    """İş nabız sınırından uzun ve ikinci bir worker boşta; yine de tek teslim olmalı."""
    lab.start()
    for name in ("a", "b", "c"):
        lab.send("hold", name, 12 if name == "a" else 0.5)
    lab.wait("start:a:retries=0")
    lab.start()
    lab.wait("end:a")
    lab.wait("end:c")
    events = lab.events()
    assert [e for e in events if e.startswith("start:")].count("start:a:retries=0") == 1
    assert sorted(events) == sorted(
        [f"start:{n}:retries=0" for n in "abc"] + [f"end:{n}" for n in "abc"]
    )


def test_single_worker_runs_one_job_at_a_time(lab: Lab) -> None:
    for name in ("a", "b", "c"):
        lab.send("hold", name, 0.3)
    lab.start()
    lab.wait("end:c")
    kinds = [event.split(":")[0] for event in lab.events()]
    assert kinds == ["start", "end"] * 3


def test_time_limit_cannot_interrupt_native_code(lab: Lab) -> None:
    lab.start()
    lab.send("overrun", "python", 5, blocking=False)
    interrupted = lab.wait("interrupted:python")
    lab.send("overrun", "native", 5, blocking=True)
    lab.wait("start:native")
    native = eventually(
        lambda: bool({"interrupted:native", "end:native"} & set(lab.events())), 20, 0.1
    )
    print(f"python kodu {interrupted:.1f} sn, C çağrısı {native:.1f} sn sonra durdu (sınır 1 sn)")
    assert native > 4  # PDF ve OCR işi ayrı süreçte sınırlandırılmalı (S1-2)


def test_closed_broker_leaves_no_connection(stack: Stack) -> None:
    """Dramatiq'in kendi kapatması bağlantıyı açık bırakır."""
    broker = make_broker(stack.settings)
    broker.client.ping()
    (connection,) = broker.client.connection_pool._available_connections
    assert connection._sock is not None
    broker.close()
    assert connection._sock is None
