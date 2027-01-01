"""Tür setleri bütün mü ve puanlama dürüst mü? Yöntemler burada çalıştırılmaz (README.md)."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.exam.documents import ROOT

from .contents import DEVELOPMENT, EXAM
from .documents import ANSWERS, INVOICE, answers, typed
from .run import METHODS, summary


def test_sets_are_complete() -> None:
    assert len(answers("tur")) == 3 * len(DEVELOPMENT)
    kinds = Counter(item["kind"] for item in answers("tur-sinav"))
    assert kinds.pop(INVOICE) == 20
    assert kinds == Counter({content.kind: 3 for content in EXAM})


def test_exam_titles_are_new() -> None:
    known = {title.casefold() for content in DEVELOPMENT for title in content.titles}
    assert known.isdisjoint(t.casefold() for content in EXAM for t in content.titles)


@pytest.mark.parametrize("name", ANSWERS)
def test_files_are_the_frozen_ones(name: str) -> None:
    if not (ROOT / name).exists():
        pytest.skip("belgeler bu makinede yok")
    assert len(list(typed(name))) == len(answers(name))


def test_undecided_is_not_counted_as_right() -> None:
    def item(kind: str, title: str | None, model: str | None) -> dict[str, str | None]:
        return {"kind": kind, "title": title, "model": model}

    found = [
        item(INVOICE, "invoice", "invoice"),
        item(INVOICE, "invoice", "other"),
        item("teklif", "other", "other"),
        item("teklif", None, "invoice"),
    ]
    result = summary(found, METHODS["Başlık ve model"])
    assert result["counts"] == {
        ("invoice", "invoice"): 1,
        ("invoice", None): 1,
        ("other", "other"): 1,
        ("other", "invoice"): 1,
    }
    assert result["macro_f1"] == pytest.approx((1 / 2 + 2 / 3) / 2)
