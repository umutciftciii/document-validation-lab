"""Yanlış veritabanına bağlanan temizlikçi dosyaları silmemelidir."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from docflow_worker.leftovers import FEW_ORPHANS, owner_of, remove_orphans

OLD = datetime.now(UTC) - timedelta(days=1)


class Store:
    def __init__(self, owners: list[tuple[UUID, UUID]]) -> None:
        self.owners = owners
        self.deleted: list[str] = []

    def walk(self, prefix: str) -> Iterator[tuple[str, datetime]]:
        for tenant, document in self.owners:
            yield f"{tenant}/{document}/original", OLD
        yield f"deleted/{uuid4()}/{uuid4()}", OLD

    def delete_prefix(self, prefix: str) -> None:
        self.deleted.append(prefix)


class Finder:
    def __init__(self, known: list[tuple[UUID, UUID]]) -> None:
        self.known = known

    def execute(self, *_: object) -> Finder:
        return self

    def fetchall(self) -> list[tuple[UUID, UUID]]:
        return self.known


@pytest.mark.parametrize(
    ("known", "orphans", "deleted"),
    [
        (0, FEW_ORPHANS, FEW_ORPHANS),
        (0, FEW_ORPHANS + 1, 0),
        (30, 30, 30),
        (30, 31, 0),
    ],
)
def test_suspicious_number_of_orphans_is_not_deleted(
    known: int, orphans: int, deleted: int
) -> None:
    owners = [(uuid4(), uuid4()) for _ in range(known + orphans)]
    store = Store(owners)
    finder = cast(Any, Finder(owners[:known]))
    assert remove_orphans(finder, cast(Any, store)) == len(store.deleted) == deleted


@pytest.mark.parametrize(
    "key", ["a", "deleted/x/y", f"deleted/{uuid4()}/{uuid4()}", f"{uuid4()}/{uuid4()}", "//"]
)
def test_other_keys_have_no_owner(key: str) -> None:
    assert owner_of(key) is None
