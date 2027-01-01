"""Faturaya özel doğrulama kuralları (WP-08).

Kural değeri düzeltmez, yalnızca işaretler. Hesap için gereken değer boşsa veya biçimi bozuksa
kural bakılmamış sayılır; boş alanın nedeni zaten ayrıca bildirilir.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from docflow_contracts.types import Extraction, FieldValue, ReasonCode

from docflow_worker.layers.validation.rules import Rule, Verdict

TOLERANCE = Decimal("0.02")  # kuruş yuvarlaması (docs/04)
LEAST_DIGITS = 5  # yabancı numaralar dahil; daha azı numara değildir


def amount(row: Mapping[str, FieldValue], name: str) -> Decimal | None:
    field = row.get(name)
    if field is None or not isinstance(field.value, str):
        return None
    try:
        number = Decimal(field.value)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def total(extraction: Extraction) -> Verdict:
    net, tax, gross = (amount(extraction.fields, n) for n in ("subtotal", "tax_total", "total"))
    if net is None or tax is None or gross is None:
        return Verdict.unchecked()
    return Verdict.of(abs(net + tax - gross) <= TOLERANCE, "total")


def payable(extraction: Extraction) -> Verdict:
    gross, due = (amount(extraction.fields, n) for n in ("total", "payable_total"))
    if gross is None or due is None:
        return Verdict.unchecked()
    # Tevkifat bulunamadıysa sıfır sayılır: gözden kaçan tevkifat uyuşmazlık olarak görünmelidir.
    withheld = amount(extraction.fields, "withholding_total") or Decimal(0)
    return Verdict.of(abs(gross - withheld - due) <= TOLERANCE, "payable_total")


def line_items(extraction: Extraction) -> Verdict:
    net = amount(extraction.fields, "subtotal")
    lines = [amount(row, "line_total") for row in extraction.tables.get("line_items", [])]
    known = [line for line in lines if line is not None]
    if net is None or not lines or len(known) < len(lines):
        return Verdict.unchecked()
    return Verdict.of(abs(sum(known) - net) <= TOLERANCE, "subtotal")


def is_vkn(number: str) -> bool:
    total = 0
    for index, digit in enumerate(map(int, number[:9])):
        shifted = (digit + 9 - index) % 10
        if shifted:
            total += (shifted * 2 ** (9 - index)) % 9 or 9
    return -total % 10 == int(number[9])


def is_tckn(number: str) -> bool:
    digits = list(map(int, number))
    tenth = (sum(digits[0:9:2]) * 7 - sum(digits[1:8:2])) % 10
    return digits[0] != 0 and digits[9] == tenth and digits[10] == sum(digits[:10]) % 10


def tax_id(extraction: Extraction) -> Verdict:
    """10 hane VKN, 11 hane TCKN olarak denetlenir; yabancı numaranın kuralı bilinmez."""
    field = extraction.fields.get("supplier_tax_id")
    if field is None or not isinstance(field.value, str):
        return Verdict.unchecked()
    number = "".join(field.value.split())
    if sum(c.isdigit() for c in number) < LEAST_DIGITS:
        return Verdict.of(False, "supplier_tax_id")
    if not (number.isascii() and number.isdigit() and len(number) in (10, 11)):
        return Verdict.unchecked()
    return Verdict.of((is_vkn if len(number) == 10 else is_tckn)(number), "supplier_tax_id")


RULES: dict[ReasonCode, Rule] = {
    "TAX_ID_INVALID": tax_id,
    "TOTAL_MISMATCH": total,
    "PAYABLE_MISMATCH": payable,
    "LINE_ITEMS_MISMATCH": line_items,
}
