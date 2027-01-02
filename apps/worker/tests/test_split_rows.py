"""Örnekle okunan tabloda alt satıra taşan yazı ayrı satır sayılmaz."""

from __future__ import annotations

from docflow_contracts.types import Evidence, FieldValue, TableDefinition
from docflow_worker.layers.extraction.split_rows import Row, merged

TABLE = TableDefinition.model_validate(
    {
        "name": "kalemler",
        "required": False,
        "columns": [
            {"name": "ad", "type": "string", "required": False},
            {"name": "miktar", "type": "decimal", "required": False},
        ],
    }
)
EMPTY = FieldValue.missing("not_found")


def cell(value: str, top: float, left: float = 0.1) -> FieldValue:
    box = (left, top, left + 0.2, top + 0.01)
    evidence = Evidence(source="text_layer", page=1, bbox=box, excerpt=value)
    return FieldValue(value=value, raw_value=value, evidence=evidence)


def row(name: str, top: float, amount: str | None = None) -> Row:
    return {"ad": cell(name, top), "miktar": cell(amount, top, 0.5) if amount else EMPTY}


SHOWN = [row("Vida", 0.1, "3")]


def names(rows: list[Row], shown: list[Row] = SHOWN) -> list[object]:
    return [item["ad"].value for item in merged(rows, shown, TABLE)]


def test_text_below_joins_the_row_above() -> None:
    rows = [row("DİRSEK 90°", 0.10, "40"), row("DN50", 0.112), row("Koltuk", 0.14, "2")]
    (first, second) = merged(rows, SHOWN, TABLE)
    assert (first["ad"].value, second["ad"].value) == ("DİRSEK 90° DN50", "Koltuk")
    assert first["ad"].evidence is not None
    assert first["ad"].evidence.bbox == (0.1, 0.10, 0.1 + 0.2, 0.112 + 0.01)
    assert first["ad"].evidence.excerpt == "DİRSEK 90° DN50"


def test_text_above_joins_the_row_below() -> None:
    rows = [row("Koltuk", 0.10, "2"), row("DİRSEK 90°", 0.13), row("DN50", 0.142, "40")]
    assert names(rows) == ["Koltuk", "DİRSEK 90° DN50"]


def test_distant_row_stays() -> None:
    assert names([row("Vida", 0.10, "1"), row("Hediye", 0.14)]) == ["Vida", "Hediye"]


def test_example_with_single_cell_rows_changes_nothing() -> None:
    rows = [row("Vida", 0.10, "1"), row("M8", 0.112)]
    assert names(rows, [row("Not", 0.1)]) == ["Vida", "M8"]
    assert names(rows, []) == ["Vida", "M8"]
