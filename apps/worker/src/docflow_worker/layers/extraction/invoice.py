"""Faturaya özgü aritmetik. Yalnızca `invoice` şemasında kullanılır.

Hiçbir değer hesaplanıp yazılmaz: aritmetik, belgede basılı sayılar arasından doğrusunu seçer.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from itertools import combinations

from docflow_contracts.types import FieldValue, ValueType

from docflow_worker.layers.extraction.grounding import Grounded
from docflow_worker.layers.extraction.reading import Number, Reading

TABLE = "line_items"
CENT = Decimal("0.01")
SAMPLE_ROWS = 4
# Karıştırılan komşu değerler. Modele ayrıca sorulur ve atılır: sipariş numarası için yer varsa,
# fatura numarası olmayan belgede onun yerine yazılmaz.
NEIGHBOURS: dict[str, dict[str, ValueType]] = {
    "supplier_tax_id": {"buyer_name": "string", "buyer_tax_id": "string"},
    "invoice_number": {"order_number": "string"},
    "issue_date": {"due_date": "date"},
    "currency": {"gross_total_before_discount": "decimal", "discount_total": "decimal"},
}


def balanced_rows(reading: Reading) -> dict[int, Number]:
    """Miktar × birim fiyat (− iskonto) = tutar eşitliğini sağlayan satırlar ve tutarları.

    Birçok satırda aynı sağ kenarda duran sütun seçilir; rastlantısal eşitlikler böylece elenir.
    """
    by_line: dict[int, list[Number]] = {}
    for number in reading.numbers:
        if number.value > 0:
            by_line.setdefault(number.line, []).append(number)
    hits = [n for numbers in by_line.values() for n in numbers if factors(n, numbers)]

    def column(edge: float) -> dict[int, Number]:
        return {n.line: n for n in reversed(hits) if abs(n.right - edge) <= 0.015}

    if not hits:
        return {}
    return column(max((n.right for n in hits), key=lambda edge: (len(column(edge)), edge)))


def factors(amount: Number, numbers: list[Number]) -> tuple[Number, Number] | None:
    """Çarpımı, varsa iskonto tutarı veya oranı düşülünce `amount` olan iki sayı."""
    if amount.percent or amount.value <= 1:
        return None
    others = [n for n in numbers if n.value > 0 and not set(n.tokens) & set(amount.tokens)]
    for a, b in combinations([n for n in others if not n.percent], 2):
        if set(a.tokens) & set(b.tokens):
            continue
        gross = a.value * b.value
        results = [gross]
        for c in others:
            if not set(c.tokens) & {*a.tokens, *b.tokens}:
                results.append(gross * (1 - c.value / 100))
                results += [] if c.percent else [gross - c.value]
        if any(abs(result - amount.value) <= CENT for result in results):
            return a, b
    return None


def middle_rows(reading: Reading) -> set[int]:
    """Uzun faturada modele gösterilmeyecek satırlar; bunları `rows.complete` okur."""
    lines = sorted(balanced_rows(reading))
    if len(lines) <= SAMPLE_ROWS + 2:
        return set()
    return set(range(lines[SAMPLE_ROWS], lines[-1]))


def settle_amounts(result: Grounded, reading: Reading) -> None:
    """Satır tutarı, satırın aritmetiğini sağlayan basılı sayıdır.

    Model iskontoyu tutar sanabilir veya tutarı kendisi hesaplayabilir. Miktar ve birim fiyatı
    modelinkiyle aynı olmayan eşitlik kullanılmaz.
    """
    balanced = balanced_rows(reading)
    for line, row in zip(result.lines[TABLE], result.tables[TABLE], strict=True):
        printed = balanced.get(line)
        if printed is None or amount(row["line_total"]) == printed.value:
            continue
        pair = factors(printed, [n for n in reading.numbers if n.line == line])
        given = [amount(row["quantity"]), amount(row["unit_price"])]
        if row["line_total"].value is None or (
            pair and None not in given and Counter(n.value for n in pair) == Counter(given)
        ):
            row["line_total"] = reading.number_value(printed)


def settle_totals(result: Grounded, reading: Reading) -> None:
    """Tutmayan toplamlarda, satırların toplamını matrah olarak basılı bulursa onu seçer.

    Üç değerden en az ikisi modelin yanıtıyla aynı kalmalıdır; aksi hâlde doğrulama uyarır.
    """
    fields = result.fields
    if fields["withholding_total"].value is None and (
        amount(fields["payable_total"]) in (None, amount(fields["total"]))
    ):
        fields["withholding_total"] = FieldValue.missing("not_applicable")
    names = ("subtotal", "tax_total", "total")
    given = [amount(fields[name]) for name in names]
    net, tax, gross = given
    if net is not None and tax is not None and net + tax == gross:
        return
    lines = [amount(row["line_total"]) for row in result.tables[TABLE]]
    printed = {n.value: n for n in reading.numbers if not n.percent}
    if not lines or None in lines:
        return
    net = sum((line for line in lines if line is not None), Decimal(0))
    choices = [tax] if tax is not None else []
    choices += [gross - net] if gross is not None else []
    for candidate in choices:
        chosen = (net, candidate, net + candidate)
        same = sum(a == b for a, b in zip(given, chosen, strict=True))
        if candidate > 0 and same >= 2 and all(value in printed for value in chosen):
            for name, value in zip(names, chosen, strict=True):
                fields[name] = reading.number_value(printed[value])
            return


def amount(value: FieldValue) -> Decimal | None:
    return Decimal(str(value.value)) if value.value is not None else None
