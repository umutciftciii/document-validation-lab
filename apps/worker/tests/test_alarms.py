"""Alarmlar ölçülemeyen değerle açılmaz, kapanmaz; dalgalanma alarm üretmez."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from docflow_core.settings import MonitorSettings
from docflow_worker import monitor
from docflow_worker.alarms import CONSECUTIVE, RULES, Alarms, Sample
from pydantic import SecretStr

GOOD = Sample(
    api_up=True,
    database_up=True,
    queue_up=True,
    storage_up=True,
    workers=1,
    webhook_workers=1,
    oldest_waiting_seconds=600,
    system_errors=2,
    purge_overdue=0,
    webhooks_overdue=0,
    api_errors=4,
    disk_free_ratio=0.3,
)
BAD: dict[str, dict[str, Any]] = {
    "api_down": {"api_up": False},
    "database_down": {"database_up": False},
    "queue_down": {"queue_up": False},
    "storage_down": {"storage_up": False},
    "worker_missing": {"workers": 0},
    "webhook_worker_missing": {"webhook_workers": 0},
    "jobs_delayed": {"oldest_waiting_seconds": 901},
    "jobs_failing": {"system_errors": 3},
    "deletion_delayed": {"purge_overdue": 1},
    "webhooks_delayed": {"webhooks_overdue": 1},
    "api_errors": {"api_errors": 5},
    "disk_low": {"disk_free_ratio": 0.05},
}


@pytest.mark.parametrize("name", list(RULES))
def test_alarm_opens_and_closes_once(name: str) -> None:
    alarms, bad = Alarms(), replace(GOOD, **BAD[name])
    assert alarms.update(GOOD) == ([], [])
    opened = [alarms.update(bad)[0] for _ in range(CONSECUTIVE + 2)]
    assert opened == [[]] * (CONSECUTIVE - 1) + [[name], [], []]
    closed = [alarms.update(GOOD)[1] for _ in range(CONSECUTIVE + 1)]
    assert closed == [[]] * (CONSECUTIVE - 1) + [[name], []]


def test_brief_change_is_ignored() -> None:
    alarms, bad = Alarms(), replace(GOOD, workers=0)
    for _ in range(5):
        for _ in range(CONSECUTIVE - 1):
            assert alarms.update(bad) == ([], [])
        assert alarms.update(GOOD) == ([], [])


def test_unknown_value_keeps_the_state() -> None:
    alarms = Alarms()
    for _ in range(CONSECUTIVE):
        alarms.update(replace(GOOD, purge_overdue=1))
    unknown = Sample(api_up=True, database_up=True)
    for _ in range(CONSECUTIVE):
        assert alarms.update(unknown) == ([], [])
    assert alarms.open == {"deletion_delayed"}


def test_every_alarm_is_in_the_runbook() -> None:
    """docs/ klasörü public kopyada yoktur; orada denetlenmez."""
    runbook = Path(__file__).parents[3] / "docs/14-ISLETIM.md"
    if not runbook.exists():
        pytest.skip("docs/ bu kopyada yok")
    text = runbook.read_text()
    assert [name for name in RULES if f"`{name}`" not in text] == []


def test_api_errors_are_counted_in_a_window(monkeypatch: pytest.MonkeyPatch) -> None:
    watcher = monitor.Monitor(
        MonitorSettings(queue_url=SecretStr("redis://x"), dispatcher_database_url=SecretStr("x"))
    )
    clock = 0.0
    total = 0

    class Page:
        def __enter__(self) -> Page:
            return self

        def __exit__(self, *_: object) -> None: ...

        def read(self) -> bytes:
            lines = [
                "# TYPE docflow_http_requests_total counter",
                f'docflow_http_requests_total{{method="GET",route="/a",status="500"}} {total}',
                'docflow_http_requests_total{method="GET",route="/a",status="404"} 99',
            ]
            return ("\n".join(lines) + "\n").encode()

    monkeypatch.setattr(monitor.opener, "open", lambda *_, **__: Page())
    monkeypatch.setattr("time.monotonic", lambda: clock)
    found = []
    # Son ikisi: API yeniden başladı; pencere dışındaki hatalar sayılmaz.
    for clock, total in ((0, 7), (60, 9), (120, 12), (360, 12), (460, 1), (900, 1)):  # noqa: B007
        found.append(watcher.count_api_errors())
    assert found == [0, 2, 5, 3, 1, 0]
