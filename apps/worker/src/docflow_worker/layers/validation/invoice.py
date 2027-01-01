"""Faturaya özel doğrulama kuralları (WP-08).

Kural değeri düzeltmez, yalnızca işaretler. Hesap için gereken değer boşsa veya biçimi bozuksa
kural bakılmamış sayılır; boş alanın nedeni zaten ayrıca bildirilir.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from decimal import Decimal, InvalidOperation

from docflow_contracts.tax_ids import is_valid, normal
from docflow_contracts.types import Extraction, FieldValue, ReasonCode

from docflow_worker.layers.validation.rules import OwnRule, Rule, Verdict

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


def tax_id(extraction: Extraction) -> Verdict:
    """10 hane VKN, 11 hane TCKN olarak denetlenir; yabancı numaranın kuralı bilinmez."""
    field = extraction.fields.get("supplier_tax_id")
    if field is None or not isinstance(field.value, str):
        return Verdict.unchecked()
    if sum(c.isdigit() for c in field.value) < LEAST_DIGITS:
        return Verdict.of(False, "supplier_tax_id")
    valid = is_valid(normal(field.value))
    return Verdict.unchecked() if valid is None else Verdict.of(valid, "supplier_tax_id")


def own_tax_id(extraction: Extraction, own_ids: Collection[str]) -> Verdict:
    """Alış faturasının satıcısı biz olamayız: alıcı ile satıcı karışmıştır."""
    field = extraction.fields.get("supplier_tax_id")
    if not own_ids or field is None or not isinstance(field.value, str):
        return Verdict.unchecked()
    return Verdict.of(normal(field.value) not in own_ids, "supplier_tax_id")


RULES: dict[ReasonCode, Rule] = {
    "TAX_ID_INVALID": tax_id,
    "TOTAL_MISMATCH": total,
    "PAYABLE_MISMATCH": payable,
    "LINE_ITEMS_MISMATCH": line_items,
}
# Şemanın değil, kuruluşun ayarıyla çalışır: numara tanımlıysa bakılır.
OWN_RULES: dict[ReasonCode, OwnRule] = {"OWN_TAX_ID_AS_SUPPLIER": own_tax_id}
