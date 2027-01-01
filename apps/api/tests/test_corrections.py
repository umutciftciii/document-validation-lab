"""Düzeltmenin hücrelere uygulanması; veritabanı gerekmez."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from docflow_api.corrections import Cells, Edit, ReviewRequest, correct
from docflow_api.errors import ApiError
from docflow_contracts.types import DocumentSchema, Evidence, Extraction, FieldValue
from pydantic import ValidationError

INVOICE = DocumentSchema.model_validate_json(
    (Path(__file__).parents[3] / "packages/contracts/schemas/invoice.v1.json").read_text("utf-8")
)
READ = Evidence(source="ocr", page=1, bbox=(0, 0, 1, 1), excerpt="1.200,00")
CELLS: Cells = {
    "total": FieldValue(value="1200.00", raw_value="1.200,00", evidence=READ),
    "issue_date": FieldValue.missing("not_found"),
    **{
        f"line_items[{row}].{name}": FieldValue(value=value, evidence=READ)
        for row, line in enumerate(("10.00", "20.00", "30.00"))
        for name, value in (("description", f"kalem {row}"), ("line_total", line))
    },
}


def save(*changes: tuple[str, Any], removed: tuple[str, ...] = ()) -> tuple[Extraction, list[Edit]]:
    items = [
        {"path": path, "value": value} | ({"missing_reason": "illegible"} if value is None else {})
        for path, value in changes
    ]
    request = ReviewRequest.model_validate(
        {"action": "save", "expected_revision": 1, "changes": items, "removed_rows": removed}
    )
    return correct(CELLS, request, INVOICE)


def totals(extraction: Extraction) -> list[Any]:
    return [row["line_total"].value for row in extraction.tables["line_items"]]


def test_changed_value_is_marked_as_manual() -> None:
    result, edits = save(("total", "1250.00"), ("issue_date", "2026-07-05"))
    total = result.fields["total"]
    assert (total.value, total.raw_value, total.confidence) == ("1250.00", None, None)
    assert total.evidence == Evidence(source="manual", page=None, bbox=None, excerpt=None)
    assert edits == [
        Edit("total", "1200.00", "1250.00"),
        Edit("issue_date", None, "2026-07-05"),
    ]
    assert result.tables["line_items"][0]["line_total"].evidence == READ


def test_same_value_is_not_a_change() -> None:
    result, edits = save(("total", "1200.00"))
    assert edits == []
    assert result.fields["total"].evidence == READ


def test_value_can_be_cleared() -> None:
    result, edits = save(("total", None))
    assert (result.fields["total"].value, result.fields["total"].missing_reason) == (
        None,
        "illegible",
    )
    assert edits == [Edit("total", "1200.00", None)]


def test_row_is_added_after_the_last_one() -> None:
    result, edits = save(("line_items[3].line_total", "40.00"))
    assert totals(result) == ["10.00", "20.00", "30.00", "40.00"]
    assert result.tables["line_items"][3]["description"].missing_reason == "not_found"
    assert edits == [Edit("line_items[3].line_total", None, "40.00")]


def test_removed_row_closes_the_gap() -> None:
    result, edits = save(
        ("line_items[2].line_total", "31.00"),
        ("line_items[3].line_total", "40.00"),
        removed=("line_items[0]",),
    )
    assert totals(result) == ["20.00", "31.00", "40.00"]
    assert Edit("line_items[0].line_total", "10.00", None) in edits
    assert Edit("line_items[2].line_total", "30.00", "31.00") in edits
    assert totals(save(removed=tuple(f"line_items[{i}]" for i in range(3)))[0]) == []


@pytest.mark.parametrize(
    ("changes", "removed", "kind"),
    [
        ([("total", "1.200,00")], (), "invalid_format"),
        ([("total", 1200)], (), "invalid_format"),
        ([("issue_date", "2026-02-30")], (), "invalid_format"),
        ([("supplier_name", " ")], (), "invalid_format"),
        ([("iban", "x")], (), "unknown_path"),
        ([("line_items[0].iban", "x")], (), "unknown_path"),
        ([("taxes[0].rate", "x")], (), "unknown_path"),
        ([("line_items[4].line_total", "1.00")], (), "row_gap"),
        ([("line_items[9999999].line_total", "1.00")], (), "unknown_path"),
        ([], ("line_items[3]",), "unknown_path"),
        ([], ("line_items[99999999999]",), "unknown_path"),
        ([], ("taxes[0]",), "unknown_path"),
        ([("line_items[1].line_total", "1.00")], ("line_items[1]",), "removed_row_changed"),
    ],
)
def test_wrong_correction_is_refused(
    changes: list[tuple[str, Any]], removed: tuple[str, ...], kind: str
) -> None:
    with pytest.raises(ApiError) as caught:
        save(*changes, removed=removed)
    assert caught.value.status == 422
    assert caught.value.details is not None
    assert [error["type"] for error in caught.value.details["errors"]] == [kind]


CHANGE = {"path": "total", "value": "1.00"}


@pytest.mark.parametrize(
    "body",
    [
        {"action": "save"},
        {"action": "save", "changes": []},
        {"action": "reject"},
        {"action": "reject", "reason": ""},
        {"action": "reject", "reason": "x", "changes": [CHANGE]},
        {"action": "reject", "reason": "x", "removed_rows": ["line_items[0]"]},
        {"action": "approve", "changes": [CHANGE, CHANGE]},
        {"action": "save", "changes": [{"path": "total", "value": None}]},
        {"action": "save", "changes": [CHANGE | {"missing_reason": "illegible"}]},
        {"action": "save", "changes": [CHANGE | {"value": 1.5}]},
        {"action": "save", "changes": [CHANGE | {"path": "line_items[01].quantity"}]},
        {"action": "save", "removed_rows": ["line_items[1]", "line_items[1]"]},
        {"action": "sil", "changes": [CHANGE]},
        {"action": "approve", "expected_revision": 0},
    ],
)
def test_inconsistent_request_is_refused(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReviewRequest.model_validate({"expected_revision": 1} | body)
