"""Belge türüne özel kuralların ortak biçimi."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

from docflow_contracts.types import Extraction


@dataclass(frozen=True)
class Verdict:
    """`checked=False`: kurala bakılamadı. `field`: kuralı bozan başlık alanı."""

    checked: bool
    field: str | None = None

    @classmethod
    def unchecked(cls) -> Verdict:
        return cls(checked=False)

    @classmethod
    def of(cls, holds: bool, field: str) -> Verdict:
        return cls(checked=True, field=None if holds else field)


type Rule = Callable[[Extraction], Verdict]
type OwnRule = Callable[[Extraction, Collection[str]], Verdict]
