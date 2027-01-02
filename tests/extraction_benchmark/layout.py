"""Modelsiz aday: etiket okumaz, yalnızca konum ve aritmetik kullanır.

Etiketsiz ayırt edilemeyen alanlarda (hangi tarih, hangi numara) sayfadaki ilk uygun değeri alır.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from decimal import Decimal

from docflow_contracts.types import DocumentSchema, DocumentText, Example, Extraction, FieldValue
from docflow_worker.layers.extraction import invoice
from docflow_worker.layers.extraction.grounding import NOT_FOUND, Row
from docflow_worker.layers.extraction.reading import (
    CURRENCIES,
    Line,
    Number,
    Reading,
    dates,
    segments,
)


class LayoutExtractor:
    version = "layout-1"

    def extract(
        self,
        text: DocumentText,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        examples: Sequence[Example] = (),
    ) -> Extraction:
        reading = Reading(text)
        amounts = invoice.balanced_rows(reading)
        fields: Row = {item.name: NOT_FOUND for item in schema.fields}
        fields["withholding_total"] = FieldValue.missing("not_applicable")
        first = min(amounts, default=len(reading.lines))
        fields |= header(reading, reading.lines[:first])
        rows = [line_item(reading, line, amount) for line, amount in sorted(amounts.items())]
        if amounts:
            net = sum((n.value for n in amounts.values()), Decimal(0))
            below = [n for n in reading.numbers if n.line > max(amounts)]
            fields |= totals(reading, net, below)
        return Extraction(fields=fields, tables={invoice.TABLE: rows})


def header(reading: Reading, lines: list[Line]) -> Row:
    found: Row = {}
    for line in lines:
        title = segments(line)[0]
        if len(title) > 1 and not re.search(r"\d", "".join(t.text for t in title)):
            found.setdefault("supplier_name", reading.text_value(title))
        for token in line:
            text = token.text.strip(".,")
            if re.fullmatch(r"\d{10,11}", text):
                found.setdefault("supplier_tax_id", reading.value(text, [token]))
            elif days := dates(text):
                found.setdefault("issue_date", reading.value(days[0], [token]))
            elif len(text) > 5 and re.search(r"\d{3}", text) and re.search("[A-Z]", text):
                found.setdefault("invoice_number", reading.value(text, [token]))
    for token in (token for line in reading.lines for token in line):
        mark = re.sub(r"[\d.,'()\-%:;]", "", token.text).lower()
        code = CURRENCIES.get(mark, mark.upper())
        if code in CURRENCIES.values():
            found.setdefault("currency", reading.value(code, [token]))
    return found


def line_item(reading: Reading, line: int, amount: Number) -> Row:
    pair = next(invoice.factors(amount, [n for n in reading.numbers if n.line == line]), None)
    if pair is None:
        raise ValueError("tutarı doğrulanmamış satır")
    # Miktar tam sayıdır; ikisi de öyleyse küçük olandır.
    quantity, price = sorted(pair, key=lambda n: (n.value != n.value.to_integral_value(), n.value))
    used = {*amount.tokens, *quantity.tokens, *price.tokens}
    parts = [p for p in segments([t for t in reading.lines[line] if t not in used])]
    text = max(parts, key=lambda part: sum(c.isalpha() for t in part for c in t.text), default=None)
    return {
        "description": reading.text_value(text) if text else NOT_FOUND,
        "quantity": reading.number_value(quantity),
        "unit_price": reading.number_value(price),
        "line_total": reading.number_value(amount),
    }


def totals(reading: Reading, net: Decimal, numbers: list[Number]) -> Row:
    """Matrah + vergi = toplam eşitliğini sağlayan basılı üçlü; satır toplamına uyan önce."""
    numbers = [n for n in numbers if n.value > 0 and not n.percent]
    printed = {n.value: n for n in numbers}
    triples = [
        (base, printed[gross.value - base.value], gross)
        for base in numbers
        for gross in numbers
        if 0 < gross.value - base.value <= base.value * Decimal("0.3")
        and gross.value - base.value in printed
    ]
    if not triples:
        return {}
    base, tax, gross = max(triples, key=lambda t: (t[0].value == net, t[2].value, -t[2].line))
    found = {"subtotal": base, "tax_total": tax, "total": gross, "payable_total": gross}
    for payable in numbers:
        held = printed.get(gross.value - payable.value)
        if payable.line > gross.line and held and held.value < tax.value:
            found |= {"payable_total": payable, "withholding_total": held}
            break
    return {name: reading.number_value(number) for name, number in found.items()}
