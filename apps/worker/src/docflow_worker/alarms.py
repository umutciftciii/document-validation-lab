"""Alarm kuralları. Ne yapılacağı docs/14-ISLETIM.md içindedir.

Ölçülemeyen değer None'dır ve alarmın durumunu değiştirmez: veritabanına ulaşılamaması
kuyruğun düzeldiği anlamına gelmez.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

# Yüklenen dosyadan değil sistemden kaynaklanan hatalar.
SYSTEM_ERRORS = frozenset(
    {
        "EXTRACTION_INVALID",
        "INTERNAL_ERROR",
        "PROCESSING_TIMEOUT",
        "PROVIDER_UNAVAILABLE",
        "SERVICE_UNAVAILABLE",
    }
)
# Kısa süren dalgalanma alarm üretmez.
CONSECUTIVE = 3


@dataclass(frozen=True)
class Sample:
    """Bir turda ölçülenler."""

    api_up: bool
    database_up: bool
    queue_up: bool | None = None
    storage_up: bool | None = None
    workers: int | None = None
    webhook_workers: int | None = None
    oldest_waiting_seconds: float | None = None
    system_errors: int | None = None
    purge_overdue: int | None = None
    webhooks_overdue: int | None = None
    api_errors: int | None = None
    disk_free_ratio: float | None = None


def unless_none[T](value: T | None, bad: Callable[[T], bool]) -> bool | None:
    return None if value is None else bad(value)


RULES: dict[str, Callable[[Sample], bool | None]] = {
    "api_down": lambda s: not s.api_up,
    "database_down": lambda s: not s.database_up,
    "queue_down": lambda s: unless_none(s.queue_up, lambda up: not up),
    "storage_down": lambda s: unless_none(s.storage_up, lambda up: not up),
    "worker_missing": lambda s: unless_none(s.workers, lambda n: n == 0),
    "webhook_worker_missing": lambda s: unless_none(s.webhook_workers, lambda n: n == 0),
    "jobs_delayed": lambda s: unless_none(s.oldest_waiting_seconds, lambda t: t > 15 * 60),
    "jobs_failing": lambda s: unless_none(s.system_errors, lambda n: n >= 3),
    "deletion_delayed": lambda s: unless_none(s.purge_overdue, lambda n: n > 0),
    "webhooks_delayed": lambda s: unless_none(s.webhooks_overdue, lambda n: n > 0),
    "api_errors": lambda s: unless_none(s.api_errors, lambda n: n >= 5),
    "disk_low": lambda s: unless_none(s.disk_free_ratio, lambda r: r < 0.1),
}


class Alarms:
    def __init__(self) -> None:
        self.open: set[str] = set()
        self._against = dict.fromkeys(RULES, 0)

    def update(self, sample: Sample) -> tuple[list[str], list[str]]:
        """Bu turda açılan ve kapanan alarmlar. İkisi de art arda ölçüm ister."""
        opened, closed = [], []
        for name, rule in RULES.items():
            bad = rule(sample)
            if bad is None:
                continue
            if bad == (name in self.open):
                self._against[name] = 0
                continue
            self._against[name] += 1
            if self._against[name] < CONSECUTIVE:
                continue
            self._against[name] = 0
            if bad:
                self.open.add(name)
                opened.append(name)
            else:
                self.open.remove(name)
                closed.append(name)
        return opened, closed
