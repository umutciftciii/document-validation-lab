"""Belge türüne özel kuralların ortak biçimi."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

from docflow_contracts.types import Extraction

type Cell = tuple[str, int, str]  # tablo, satır, sütun


@dataclass(frozen=True)
class Verdict:
    """`checked=False`: kurala bakılamadı. `fields` ve `cells`: kuralı bozan değerler."""

    checked: bool
    fields: tuple[str, ...] = ()
    cells: tuple[Cell, ...] = ()

    @classmethod
    def unchecked(cls) -> Verdict:
        return cls(checked=False)

    @classmethod
    def of(cls, holds: bool, field: str) -> Verdict:
        return cls(checked=True, fields=() if holds else (field,))


type Rule = Callable[[Extraction], Verdict]
type OwnRule = Callable[[Extraction, Collection[str]], Verdict]
type CodeRule = Callable[[Extraction, Collection[str]], Verdict]
