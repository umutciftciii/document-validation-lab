"""Tür setleri bütün mü ve puanlama dürüst mü? Yöntemler burada çalıştırılmaz (README.md)."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.exam.documents import ROOT

from .contents import DEVELOPMENT, EXAM
from .contents_second import SECOND_EXAM
from .contents_third import THIRD_EXAM
from .documents import ANSWERS, INVOICE, answers, typed
from .run import METHODS, Answer, summary


def test_sets_are_complete() -> None:
    assert len(answers("tur")) == 3 * len(DEVELOPMENT)
    kinds = Counter(item["kind"] for item in answers("tur-sinav"))
    assert kinds.pop(INVOICE) == 20
    assert kinds == Counter({content.kind: 3 for content in EXAM})
    for name, contents in (("tur-sinav-2", SECOND_EXAM), ("tur-sinav-3", THIRD_EXAM)):
        kinds = Counter(item["kind"] for item in answers(name))
        assert kinds.pop(INVOICE) == 54
        assert kinds == Counter({content.kind: 2 for content in contents})


def test_exam_titles_are_new() -> None:
    known: set[str] = set()
    for contents in (DEVELOPMENT, EXAM, SECOND_EXAM, THIRD_EXAM):
        titles = {title.casefold() for content in contents for title in content.titles}
        assert known.isdisjoint(titles)
        known |= titles


@pytest.mark.parametrize("name", ANSWERS)
def test_files_are_the_frozen_ones(name: str) -> None:
    if not (ROOT / name).exists():
        pytest.skip("belgeler bu makinede yok")
    assert len(list(typed(name))) == len(answers(name))


def test_undecided_is_not_counted_as_right() -> None:
    found: list[Answer] = [
        {"kind": INVOICE, "title": "invoice"},
        {"kind": INVOICE, "title": None},
        {"kind": "teklif", "title": "other"},
        {"kind": "teklif", "title": "invoice"},
    ]
    result = summary(found, METHODS["Başlık"])
    assert result["counts"] == {
        ("invoice", "invoice"): 1,
        ("invoice", None): 1,
        ("other", "other"): 1,
        ("other", "invoice"): 1,
    }
    assert result["macro_f1"] == pytest.approx((1 / 2 + 2 / 3) / 2)
