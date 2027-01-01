"""Faturaya özel kurallar (WP-08): hatayı yakalar, doğru faturayı işaretlemez, tahmin yürütmez."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from docflow_contracts.types import (
    DocumentSchema,
    Extraction,
    FieldValue,
    MissingReason,
    ValidatedExtraction,
)
from docflow_validation.basic import BasicValidator

from tests.samples.generate import Sample, generate

CONTRACTS = Path(__file__).resolve().parents[3] / "packages" / "contracts"
INVOICE = DocumentSchema.model_validate_json(
    (CONTRACTS / "schemas" / "invoice.v1.json").read_text(encoding="utf-8")
)
RULES = {
    "TAX_ID_INVALID",
    "TOTAL_MISMATCH",
    "PAYABLE_MISMATCH",
    "LINE_ITEMS_MISMATCH",
    "QR_MISMATCH",
}
RIGHT = {
    "supplier_tax_id": "1234567890",
    "subtotal": "1000.00",
    "tax_total": "200.00",
    "total": "1200.00",
    "payable_total": "1200.00",
}


def value(text: str | None, reason: MissingReason = "not_found") -> FieldValue:
    return FieldValue.missing(reason) if text is None else FieldValue(value=text)


def check(lines: tuple[str | None, ...] = ("600.00", "400.00"), **changes: str | None) -> set[str]:
    return codes(validate(lines, **changes))


def validate(lines: tuple[str | None, ...], **changes: str | None) -> ValidatedExtraction:
    fields = {name: value(text) for name, text in (RIGHT | changes).items()}
    rows = [{"line_total": value(line)} for line in lines]
    return BasicValidator().validate(
        Extraction(fields=fields, tables={"line_items": rows}), INVOICE
    )


def codes(result: ValidatedExtraction) -> set[str]:
    return {str(code) for code in result.reasons} & RULES


@pytest.mark.parametrize("sample", list(generate()), ids=lambda s: s.name)
def test_samples_get_exactly_the_planned_reasons(sample: Sample) -> None:
    expected = sample.expected()
    fields = {k: value(c["value"], c["missing_reason"]) for k, c in expected["fields"].items()}
    rows = [
        {k: value(c["value"], c["missing_reason"]) for k, c in row.items()}
        for row in expected["tables"]["line_items"]
    ]
    qr = expected["qr"]
    result = BasicValidator().validate(
        Extraction(fields=fields, tables={"line_items": rows}),
        INVOICE,
        codes=[] if qr is None else [json.dumps(qr)],
    )
    assert codes(result) == {*expected["reasons"]} & RULES
    assert ("QR_MISMATCH" in result.unchecked_rules) is (qr is None)


def test_right_invoice_passes_every_rule() -> None:
    result = validate(("600.00", "400.00"))
    assert codes(result) == set()
    assert result.unchecked_rules == ["QR_MISMATCH"]


@pytest.mark.parametrize(
    ("changes", "code", "field"),
    [
        ({"total": "1200.03", "payable_total": "1200.03"}, "TOTAL_MISMATCH", "total"),
        ({"payable_total": "1100.00"}, "PAYABLE_MISMATCH", "payable_total"),
        ({"supplier_tax_id": "1234567891"}, "TAX_ID_INVALID", "supplier_tax_id"),
    ],
)
def test_broken_rule_marks_the_field(changes: dict[str, str], code: str, field: str) -> None:
    result = validate(("600.00", "400.00"), **changes)
    assert codes(result) == {code}
    assert code in result.fields[field].codes
    assert result.fields[field].field.value == changes.get(field)  # değer düzeltilmez


def test_line_items_must_add_up_to_the_subtotal() -> None:
    assert check(("600.00", "300.00")) == {"LINE_ITEMS_MISMATCH"}


def marked(*rows: tuple[str | None, str | None, str | None]) -> list[tuple[int, str]]:
    names = ("quantity", "unit_price", "line_total")
    lines = [{n: value(text) for n, text in zip(names, row, strict=True)} for row in rows]
    fields = {name: value(text) for name, text in (RIGHT | {"subtotal": None}).items()}
    result = BasicValidator().validate(
        Extraction(fields=fields, tables={"line_items": lines}), INVOICE
    )
    return [
        (index, name)
        for index, row in enumerate(result.tables["line_items"])
        for name, cell in row.items()
        if "LINE_ITEMS_MISMATCH" in cell.codes
    ]


@pytest.mark.parametrize(
    ("rows", "cells"),
    [
        ([("2", "10.00", "20.00"), (None, "10.00", "30.00")], [(1, "quantity")]),
        ([("2", None, "20.00"), ("3", "10.00", "30.00")], [(0, "unit_price")]),
        ([("2", "10.00", "30.00")], [(0, "quantity")]),
        ([("2", "10.00", "18.00")], []),  # iskonto
        ([("2", None, "20.00"), ("3", None, "30.00")], []),  # sütun basılmamış
        ([("1000", "0.33", "333.33")], []),  # birim fiyat yuvarlanmış
        ([("0.5", "1E+3", "500.00")], []),
    ],
)
def test_odd_cell_of_a_line_is_marked(
    rows: list[tuple[str | None, str | None, str | None]], cells: list[tuple[int, str]]
) -> None:
    assert marked(*rows) == cells


def test_rounding_is_tolerated() -> None:
    assert check(("600.01", "400.01"), total="1200.02") == set()


def test_withholding_lowers_only_the_payable_total() -> None:
    """T15: tevkifatlı faturada ödenecek tutar küçüktür ve uyuşmazlık değildir."""
    assert check(withholding_total="180.00", payable_total="1020.00") == set()
    assert check(withholding_total="180.00") == {"PAYABLE_MISMATCH"}


@pytest.mark.parametrize("amount", [None, "bin", "NaN", "Infinity"])
def test_rule_without_its_values_is_reported_as_unchecked(amount: str | None) -> None:
    result = validate(("600.00", "400.00"), subtotal=amount)
    assert codes(result) == set()
    assert {"TOTAL_MISMATCH", "LINE_ITEMS_MISMATCH"} <= {*result.unchecked_rules}
    assert "LINE_ITEMS_MISMATCH" in validate(("600.00", None)).unchecked_rules
    assert "LINE_ITEMS_MISMATCH" in validate(()).unchecked_rules


@pytest.mark.parametrize(
    ("number", "valid"),
    [
        ("1234567890", True),  # VKN
        ("1234567809", False),
        ("10000000146", True),  # TCKN
        ("10000000147", False),
        ("01234567890", False),  # TCKN 0 ile başlamaz
        ("DE123456789", True),  # kuralı bilinmez, bakılmaz
        ("Hayaltepe", False),
    ],
)
def test_tax_id(number: str, valid: bool) -> None:
    assert check(supplier_tax_id=number) == (set() if valid else {"TAX_ID_INVALID"})


def test_foreign_tax_id_is_not_called_checked() -> None:
    result = validate(("600.00", "400.00"), supplier_tax_id="DE123456789")
    assert "TAX_ID_INVALID" in result.unchecked_rules


@pytest.mark.parametrize(
    ("number", "marked"), [("1234567890", True), ("123 456 78 90", True), ("0000696379", False)]
)
def test_our_own_number_cannot_be_the_supplier(number: str, marked: bool) -> None:
    extraction = Extraction(fields={"supplier_tax_id": value(number)}, tables={})
    result = BasicValidator().validate(extraction, INVOICE, {"1234567890", "10000000146"})
    found = "OWN_TAX_ID_AS_SUPPLIER" in result.fields["supplier_tax_id"].codes
    assert found is marked
    assert ("OWN_TAX_ID_AS_SUPPLIER" in result.reasons) is marked


def test_without_own_numbers_nobody_is_marked() -> None:
    assert "OWN_TAX_ID_AS_SUPPLIER" not in validate(("600.00", "400.00")).reasons


# --- Karekod ---

PRINTED = {
    "invoice_number": "ORN2026000052484",
    "supplier_tax_id": "1234567890",
    "issue_date": "2026-07-05",
    "currency": "TRY",
    "total": "1200.00",
    "payable_total": "1200.00",
}
CODED = {
    "vkntckn": "1234567890",
    "avkntckn": "10000000146",
    "tarih": "2026-07-05",
    "no": "ORN2026000052484",
    "parabirimi": "TRY",
    "vergidahil": "1200.00",
    "odenecek": "1200.00",
}


def scanned(*texts: str) -> tuple[set[str], bool]:
    """Karekodla uyuşmayan alanlar ve kurala bakılıp bakılmadığı."""
    extraction = Extraction(fields={k: value(v) for k, v in PRINTED.items()}, tables={})
    result = BasicValidator().validate(extraction, INVOICE, codes=texts)
    marked = {name for name, cell in result.fields.items() if "QR_MISMATCH" in cell.codes}
    assert ("QR_MISMATCH" in result.reasons) is bool(marked)
    assert all(result.fields[name].field.value == text for name, text in PRINTED.items())
    return marked, "QR_MISMATCH" not in result.unchecked_rules


@pytest.mark.parametrize(
    ("changes", "marked"),
    [
        ({}, set()),
        ({"odenecek": "1100.00"}, {"payable_total"}),
        ({"no": "ORN2026000052485", "tarih": "2026-05-07"}, {"invoice_number", "issue_date"}),
        ({"vkntckn": "10000000146"}, {"supplier_tax_id"}),  # alıcı ile satıcı karışmış
        ({"parabirimi": "EUR"}, {"currency"}),
        ({"parabirimi": "TL", "vergidahil": "1.200,00", "odenecek": "1200,0"}, set()),
        ({"no": "orn 2026000052484", "tarih": "05.07.2026", "vergidahil": "1.200"}, set()),
        ({"odenecek": 1200.01, "vergidahil": 1200}, set()),
    ],
)
def test_qr_code_is_compared_with_the_fields(changes: dict[str, object], marked: set[str]) -> None:
    assert scanned(json.dumps(CODED | changes)) == (marked, True)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "https://ornek.test/fatura?no=1",
        "[1200]",
        "{}",
        '{"odenecek": null, "no": ["x"]}',
        '{"odenecek": "1e9", "vergidahil": NaN}',
        '{"odenecek": "1.200"}',
        "[" * 4096,
        "9" * 4096,
    ],
)
def test_other_codes_leave_the_rule_unchecked(text: str) -> None:
    assert scanned(text) == (set(), False)


def test_document_without_a_code_leaves_the_rule_unchecked() -> None:
    assert scanned() == (set(), False)


def test_closest_invoice_code_is_used() -> None:
    other = json.dumps(CODED | {"no": "ORN1", "odenecek": "5.00"})
    assert scanned("https://ornek.test", other, json.dumps(CODED)) == (set(), True)
    assert scanned(other) == ({"invoice_number", "payable_total"}, True)
