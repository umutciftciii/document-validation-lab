"""WP-11: ölçümler ve alarmlar. Alarm üç ölçüm (yaklaşık 45 saniye) sonra açılır."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest
from docflow_core.seed import demo_id
from prometheus_client.parser import text_string_to_metric_families

from .client import A, Client
from .client import readable_pdf as pdf
from .conftest import Stack, eventually

pytestmark = pytest.mark.stack

type Admin = psycopg.Connection[Any]


def raw(stack: Stack, service: str) -> str:
    script = (
        "import urllib.request as u;"
        "o = u.build_opener(u.ProxyHandler({}));"
        f"print(o.open('http://{service}:9100/metrics', timeout=5).read().decode())"
    )
    return stack.compose("exec", "-T", "dispatcher", "python", "-c", script)


def metrics(stack: Stack) -> dict[tuple[str, ...], float]:
    """Ad ve etiket değerleri; etiketler adlarına göre sıralıdır."""
    return {
        (sample.name.removeprefix("docflow_"), *sample.labels.values()): sample.value
        for family in text_string_to_metric_families(raw(stack, "monitor"))
        for sample in family.samples
    }


def open_alarms(stack: Stack) -> set[str]:
    return {key[1] for key, value in metrics(stack).items() if key[0] == "alarm" and value}


def test_metrics_describe_the_system_without_naming_anyone(client: Client, stack: Stack) -> None:
    client.processed(A)
    eventually(lambda: metrics(stack).get(("jobs_finished_last_hour", "", "succeeded"), 0) >= 1)
    # Kuyruk kesintisinden sonra nabızlar birkaç saniyede geri gelir.
    expected = {("workers", "worker"): 1, ("workers", "webhooks"): 1}
    eventually(lambda: expected.items() <= metrics(stack).items())
    found = metrics(stack)
    for service in ("api", "postgres", "queue", "object_storage"):
        assert found["up", service] == 1
    assert found["stage_seconds_last_hour", "ocr", "max"] >= 0
    assert 0 < found["disk_free_ratio",] < 1
    text = raw(stack, "monitor") + raw(stack, "api")
    assert 'route="/v1/documents"' in text
    for name in (str(demo_id(A)), "demo-a", ".pdf"):
        assert name not in text


def test_metrics_are_not_public(stack: Stack) -> None:
    assert stack.get("/metrics").status_code == 404
    ports = {p["TargetPort"] for c in stack.containers() for p in c["Publishers"] if p["URL"]}
    assert 9100 not in ports


def test_alarms_open_and_close(client: Client, stack: Stack, admin: Admin) -> None:
    """Duran worker, bekleyen iş ve geciken silme."""
    expired = client.document(A)
    stack.compose("stop", "worker", "cleaner")
    try:
        accepted = client.upload(client.session(A), pdf()).json()
        admin.execute(
            "UPDATE processing_job SET queued_at = now() - interval '1 hour' WHERE id = %s",
            [accepted["job_id"]],
        )
        admin.execute(
            "UPDATE document SET expires_at = now() - interval '2 hours' WHERE id = %s", [expired]
        )
        expected = {"worker_missing", "jobs_delayed", "deletion_delayed"}
        eventually(lambda: expected <= open_alarms(stack), 120, 3)
    finally:
        stack.up()
    eventually(lambda: not expected & open_alarms(stack), 150, 3)
    entries = [
        json.loads(line)
        for line in stack.compose("logs", "--no-log-prefix", "monitor").splitlines()
    ]
    for name in expected:
        states = [(e["level"], e["message"]) for e in entries if e.get("alarm") == name]
        assert states[-2:] == [("ERROR", "alarm açıldı"), ("INFO", "alarm kapandı")]
