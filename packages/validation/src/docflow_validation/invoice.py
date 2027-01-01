"""Faturaya özel doğrulama kuralları (WP-08).

Kural değeri düzeltmez, yalnızca işaretler. Hesap için gereken değer boşsa veya biçimi bozuksa
kural bakılmamış sayılır; boş alanın nedeni zaten ayrıca bildirilir.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from decimal import Decimal, InvalidOperation

from docflow_contracts.tax_ids import is_valid, normal
from docflow_contracts.types import Extraction, FieldValue, ReasonCode

from docflow_validation.rules import Cell, CodeRule, OwnRule, Rule, Verdict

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
    """Kalemler hem kendi içinde hem ara toplamla tutarlı olmalıdır."""
    cells = tuple(odd_cells(extraction.tables.get("line_items", [])))
    added = lines_add_up(extraction)
    return Verdict(checked=added.checked or bool(cells), fields=added.fields, cells=cells)


def odd_cells(rows: Sequence[Mapping[str, FieldValue]]) -> Iterator[Cell]:
    """Öbür kalemlerde dolu sütundaki boşluk ve miktarla çarpımı aşan tutar.

    Tutarın küçük olması hata değildir: şemada iskonto sütunu yoktur.
    """
    for index, row in enumerate(rows):
        for name in ("quantity", "unit_price"):
            if amount(row, name) is None and any(amount(other, name) is not None for other in rows):
                yield "line_items", index, name
        quantity, price, line = (amount(row, n) for n in ("quantity", "unit_price", "line_total"))
        if quantity is None or price is None or line is None:
            continue
        # Birim fiyat basılırken yuvarlanmış olabilir; fark miktarla büyür.
        rounding = quantity * Decimal(1).scaleb(min(int(price.as_tuple().exponent), 0)) / 2
        if line > quantity * price + max(TOLERANCE, rounding):
            yield "line_items", index, "quantity"


def lines_add_up(extraction: Extraction) -> Verdict:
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


# --- Karekod (GİB Karekod Standardı Kılavuzu v1.2: tarih YYYY-AA-GG, tutar 1000.00) ---


def plain(value: str) -> str:
    return re.sub(r"[\W_]", "", value).casefold()


def currency(value: str) -> str:
    return {"TL": "TRY"}.get(value.strip().upper(), value.strip().upper())


def same_amount(printed: str, coded: str) -> bool | None:
    """Kılavuza uymayan ayraç tek anlama geliyorsa okunur, gelmiyorsa tutara bakılmaz."""
    if re.fullmatch(r"\d{1,15}(\.\d{3})*,\d{1,2}", coded, re.ASCII):
        coded = coded.replace(".", "").replace(",", ".")
    if not all(re.fullmatch(r"-?\d{1,15}(\.\d{1,2})?", t, re.ASCII) for t in (printed, coded)):
        return None
    return abs(Decimal(printed) - Decimal(coded)) <= TOLERANCE


def same_date(printed: str, coded: str) -> bool | None:
    return printed == coded if re.fullmatch(r"\d{4}-\d\d-\d\d", coded, re.ASCII) else None


CODED: dict[str, tuple[str, Callable[[str, str], bool | None]]] = {
    "no": ("invoice_number", lambda printed, coded: plain(printed) == plain(coded)),
    "vkntckn": ("supplier_tax_id", lambda printed, coded: normal(printed) == normal(coded)),
    "tarih": ("issue_date", same_date),
    "parabirimi": ("currency", lambda printed, coded: currency(printed) == currency(coded)),
    "vergidahil": ("total", same_amount),
    "odenecek": ("payable_total", same_amount),
}


def coded_values(text: str) -> dict[str, str]:
    """Karekoddaki fatura bilgileri; fatura karekodu değilse (ör. ödeme, adres) boş."""
    try:
        found = json.loads(text, parse_int=str, parse_float=str)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(found, dict):
        return {}
    values = {str(k).strip().lower(): v.strip() for k, v in found.items() if isinstance(v, str)}
    return {key: values[key] for key in CODED if values.get(key)}


def qr_code(extraction: Extraction, codes: Collection[str]) -> Verdict:
    """İki yanda da bulunan değerler karşılaştırılır; birden çok karekodda en yakını alınır."""
    verdicts: list[Verdict] = []
    for coded in map(coded_values, codes):
        answers: dict[str, bool] = {}
        for key, value in coded.items():
            name, same = CODED[key]
            field = extraction.fields.get(name)
            if field is not None and isinstance(field.value, str):
                answer = same(field.value, value)
                if answer is not None:
                    answers[name] = answer
        if answers:
            verdicts.append(Verdict(True, tuple(n for n, holds in answers.items() if not holds)))
    return min(verdicts, key=lambda verdict: len(verdict.fields), default=Verdict.unchecked())


RULES: dict[ReasonCode, Rule] = {
    "TAX_ID_INVALID": tax_id,
    "TOTAL_MISMATCH": total,
    "PAYABLE_MISMATCH": payable,
    "LINE_ITEMS_MISMATCH": line_items,
}
# Şemanın değil, kuruluşun ayarıyla çalışır: numara tanımlıysa bakılır.
OWN_RULES: dict[ReasonCode, OwnRule] = {"OWN_TAX_ID_AS_SUPPLIER": own_tax_id}
CODE_RULES: dict[ReasonCode, CodeRule] = {"QR_MISMATCH": qr_code}
