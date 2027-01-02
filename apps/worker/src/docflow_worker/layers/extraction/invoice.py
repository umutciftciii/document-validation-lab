"""Faturaya özgü aritmetik. Yalnızca türü `invoice` olan şemalarda kullanılır.

Hiçbir değer hesaplanıp yazılmaz: aritmetik, belgede basılı sayılar arasından doğrusunu seçer.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from decimal import Decimal
from itertools import combinations

from docflow_contracts.types import (
    BBox,
    DocumentSchema,
    FieldDefinition,
    FieldValue,
    TableDefinition,
    ValueType,
)

from docflow_worker.layers.extraction.grounding import NOT_FOUND, UNPROVEN, Grounded, Row
from docflow_worker.layers.extraction.names import whole_name
from docflow_worker.layers.extraction.parties import in_address, settle_parties
from docflow_worker.layers.extraction.reading import Line, Number, Reading, join, segments

TABLE = "line_items"
CENT = Decimal("0.01")
SAMPLE_ROWS = 4
# Karıştırılan komşu değerler. Modele ayrıca sorulur ve atılır: sipariş numarası için yer varsa,
# fatura numarası olmayan belgede onun yerine yazılmaz.
NEIGHBOURS: dict[str, dict[str, ValueType]] = {
    "supplier_tax_id": {
        "supplier_registry_number": "string",
        "buyer_name": "string",
        "buyer_tax_id": "string",
    },
    "invoice_number": {
        "invoice_type": "string",
        "order_number": "string",
        "delivery_note_number": "string",
    },
    "issue_date": {"due_date": "date"},
    "currency": {"gross_total_before_discount": "decimal", "discount_total": "decimal"},
}
# Aritmetik ve taraf ayrımı bu alanların hepsini bekler.
FIELDS: dict[str, ValueType] = {
    "supplier_name": "string",
    "supplier_tax_id": "string",
    "invoice_number": "string",
    "issue_date": "date",
    "currency": "currency",
    "subtotal": "decimal",
    "tax_total": "decimal",
    "total": "decimal",
    "withholding_total": "decimal",
    "payable_total": "decimal",
}
COLUMNS: dict[str, ValueType] = {
    "description": "string",
    "quantity": "decimal",
    "unit_price": "decimal",
    "line_total": "decimal",
}
TAX_ID = re.compile(r"\d{10}|[1-9]\d{10}")  # VKN veya TCKN
REGISTRY = re.compile(r"\d{16}")  # MERSİS
ALIGNED = 0.03  # sayfa genişliğine oranla
VAT_COUNTRY = re.compile(
    "AT|BE|BG|CH|CY|CZ|DE|DK|EE|EL|ES|FI|FR|GB|HR|HU|IE|IT|LT|LU|LV|MT|NL|NO|PL|PT|RO|SE|SI|SK"
)
ROW_NEIGHBOURS: dict[str, dict[str, ValueType]] = {
    "description": {"product_code": "string"},
    "quantity": {"unit": "string"},
    "unit_price": {"discount": "string"},
}


def completed(schema: DocumentSchema) -> DocumentSchema:
    """Fatura şemasında istenmeyen alanlar da sorulur: toplamlar ve taraflar birbirini denetler.

    Aynı adı başka türde kullanan şema faturanın alanlarını kastetmiyordur, olduğu gibi kalır.
    """
    if schema.document_type != "invoice":
        return schema
    tables = {table.name: table for table in schema.tables}
    lines = tables.get(TABLE, TableDefinition(name=TABLE, required=False, columns=added(COLUMNS)))
    tables[TABLE] = lines.model_copy(
        update={"columns": [*lines.columns, *added(COLUMNS, lines.columns)]}
    )
    fields = [*schema.fields, *added(FIELDS, schema.fields)]
    full = schema.model_copy(update={"fields": fields, "tables": list(tables.values())})
    return full if applies(full) else schema


def added(
    standard: Mapping[str, ValueType], given: Sequence[FieldDefinition] = ()
) -> list[FieldDefinition]:
    known = {item.name for item in given}
    return [
        FieldDefinition(name=name, type=kind, required=False)
        for name, kind in standard.items()
        if name not in known
    ]


def applies(schema: DocumentSchema) -> bool:
    if schema.document_type != "invoice":
        return False
    columns = next((table.columns for table in schema.tables if table.name == TABLE), [])
    return all(
        standard.items() <= {item.name: item.type for item in given}.items()
        for standard, given in ((FIELDS, schema.fields), (COLUMNS, columns))
    )


def balanced_rows(reading: Reading) -> dict[int, Number]:
    """Miktar × birim fiyat (− iskonto) = tutar eşitliğini sağlayan satırlar ve tutarları.

    Birçok satırda aynı sağ kenarda duran sütun seçilir; rastlantısal eşitlikler böylece elenir.
    """
    by_line: dict[int, list[Number]] = {}
    for number in reading.numbers:
        if number.value > 0:
            by_line.setdefault(number.line, []).append(number)
    hits = [n for numbers in by_line.values() for n in numbers if any(factors(n, numbers))]

    def column(edge: float) -> dict[int, Number]:
        return {n.line: n for n in reversed(hits) if abs(n.right - edge) <= 0.015}

    if not hits:
        return {}
    return column(max((n.right for n in hits), key=lambda edge: (len(column(edge)), edge)))


def factors(amount: Number, numbers: list[Number]) -> Iterator[tuple[Number, Number]]:
    """Çarpımı, varsa iskonto tutarı veya oranı düşülünce `amount` olan sayı çiftleri."""
    if amount.percent or amount.value <= 1:
        return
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
            yield a, b


def middle_rows(reading: Reading) -> set[int]:
    """Uzun faturada modele gösterilmeyecek satırlar; bunları `rows.complete` okur."""
    lines = sorted(balanced_rows(reading))
    if len(lines) <= SAMPLE_ROWS + 2:
        return set()
    return set(range(lines[SAMPLE_ROWS], lines[-1]))


def settle_amounts(result: Grounded, reading: Reading) -> None:
    """Miktar, birim fiyat ve tutar, satırın aritmetiğini sağlayan basılı sayılardır.

    Model iskontoyu tutar, sıra numarasını miktar sanabilir veya sütunları kaydırabilir. Hangi
    sayının miktar olduğu, modelin doğru okuduğu satırların sütunlarından anlaşılır.
    """
    balanced = balanced_rows(reading)
    pairs: dict[int, list[tuple[Number, Number]]] = {}
    places: dict[str, list[Number]] = {"quantity": [], "unit_price": []}
    rows = list(zip(result.lines[TABLE], result.tables[TABLE], strict=True))
    for line, row in rows:
        if (printed := balanced.get(line)) is None:
            continue
        found = list(factors(printed, [n for n in reading.numbers if n.line == line]))
        pairs[line] = found + [(b, a) for a, b in found]
        given = amount(row["quantity"]), amount(row["unit_price"])
        same = [pair for pair in pairs[line] if (pair[0].value, pair[1].value) == given]
        if len(same) == 1:
            places["quantity"].append(same[0][0])
            places["unit_price"].append(same[0][1])
    for line, row in rows:
        if line not in pairs:
            continue
        given = amount(row["quantity"]), amount(row["unit_price"])
        if row["line_total"].value is None or any(
            (a.value, b.value) == given for a, b in pairs[line]
        ):
            row["line_total"] = reading.number_value(balanced[line])
        ranked = [
            (max(away(a, places["quantity"]), away(b, places["unit_price"])), index)
            for index, (a, b) in enumerate(pairs[line])
        ]
        distance, index = min(ranked)
        alone = [(a, b) for a, b in pairs[line] if given == (None, b.value)]
        if distance <= ALIGNED or len(alone) == 1:
            quantity, price = pairs[line][index] if distance <= ALIGNED else alone[0]
            row["quantity"] = reading.number_value(quantity)
            row["unit_price"] = reading.number_value(price)
            row["line_total"] = reading.number_value(balanced[line])
            row["description"] = without_quantity(row["description"], quantity)
    settle_lone_amounts(rows, reading)
    settle_prices([row for _, row in rows])


def settle_lone_amounts(rows: list[tuple[int, Row]], reading: Reading) -> None:
    """Tablodaki tek tutar sütunu, toplamı aşağıda basılıysa birim fiyat değil satır tutarıdır."""
    prices = [amount(row["unit_price"]) for _, row in rows]
    lone = [price for price in prices if price is not None]
    if not rows or len(lone) < len(rows) or any(row["line_total"].evidence for _, row in rows):
        return
    last = max(line for line, _ in rows)
    below = {n.value for n in reading.numbers if n.line > last and not n.percent}
    gross = [
        (amount(row["quantity"]) or 1) * price for (_, row), price in zip(rows, lone, strict=True)
    ]
    if sum(lone) in below and (gross == lone or sum(gross) not in below):
        for _, row in rows:
            row["line_total"], row["unit_price"] = row["unit_price"], NOT_FOUND


def without_quantity(text: FieldValue, quantity: Number) -> FieldValue:
    """Model bitişik miktar sütununu açıklamaya katmış olabilir: `2,25 Oluklu koli`."""
    evidence, number = text.evidence, quantity.tokens[0]
    prefix = f"{number.text} "
    if not (evidence and evidence.bbox and str(text.value).startswith(prefix)):
        return text
    x0, y0, x1, y1 = evidence.bbox
    if number.page != evidence.page or not (x0 == number.box[0] and y0 <= number.middle <= y1):
        return text
    rest = str(text.value).removeprefix(prefix)
    box = (number.box[2], y0, x1, y1)
    return FieldValue(
        value=rest,
        raw_value=rest,
        evidence=evidence.model_copy(update={"bbox": box, "excerpt": rest}),
    )


def settle_prices(rows: list[Row]) -> None:
    """Hiçbir satırda miktarla çarpımı tutara yaklaşmayan sütun birim fiyat değildir.

    Satırların yarısından çoğunda tutarın çok altında kalan da değildir: iskonto tutarı küçültür.
    """
    full = [
        (quantity * price, total)
        for row in rows
        if (quantity := amount(row["quantity"])) is not None
        and (price := amount(row["unit_price"])) is not None
        and (total := amount(row["line_total"])) is not None
    ]
    # Vergi veya iskonto farkı bu sınırın içinde kalır.
    near = sum(total * 2 / 3 <= gross <= total * 3 / 2 for gross, total in full)
    low = sum(gross < total * 2 / 3 for gross, total in full)
    if len(full) >= 2 and (near == 0 or 2 * low > len(full)):
        for row in rows:
            if row["unit_price"].value is not None:
                row["unit_price"] = UNPROVEN


def away(number: Number, column: list[Number]) -> float:
    """Sayının, sütundaki en yakın hizalı sayıya uzaklığı; sütun sola veya sağa dayalı olabilir."""
    edges = (min(abs(n.left - number.left), abs(n.right - number.right)) for n in column)
    return min(edges, default=1.0)


def settle_totals(result: Grounded, reading: Reading) -> None:
    fields = result.fields
    if fields["withholding_total"].value is None and (
        amount(fields["payable_total"]) in (None, amount(fields["total"]))
    ):
        fields["withholding_total"] = FieldValue.missing("not_applicable")
    settle_subtotal(result, reading)
    settle_payable(fields, reading)


def settle_payable(fields: Row, reading: Reading) -> None:
    """Modelin bulamadığı ödenecek tutar, genel toplamdan ayrı bir yerde basılıysa alınır."""
    total = fields["total"]
    if fields["payable_total"].value is not None or not total.evidence:
        return
    if amount(total) == amount(fields["subtotal"]):  # vergisiz; ikinci yer matrah olabilir
        return
    expected = (amount(total) or Decimal(0)) - (amount(fields["withholding_total"]) or Decimal(0))
    places = [n for n in reading.numbers if n.value == expected and not n.percent]
    if expected > 0 and len(places) > (1 if expected == amount(total) else 0):
        fields["payable_total"] = reading.number_value(places[-1])


def settle_subtotal(result: Grounded, reading: Reading) -> None:
    """Tutmayan toplamlarda, satırların toplamını matrah olarak basılı bulursa onu seçer.

    Üç değerden en az ikisi modelin yanıtıyla aynı kalmalıdır; aksi hâlde doğrulama uyarır.
    """
    fields = result.fields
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
            break
    else:
        # Yan yana basılmış toplamlarda model bütün değerleri bir sütun kaydırabilir.
        taxes = [n for n in printed if 0 < n < net and net + n in printed]
        if len(taxes) != 1 or gross != net + taxes[0] or net not in printed:
            return
        chosen = (net, taxes[0], gross)
    for name, value in zip(names, chosen, strict=True):
        fields[name] = reading.number_value(printed[value])


def amount(value: FieldValue) -> Decimal | None:
    return Decimal(str(value.value)) if value.value is not None else None


# --- Taraflar ve numaralar ---


def settle_header(
    answer: Mapping[str, object],
    result: Grounded,
    reading: Reading,
    own_ids: Collection[str] = (),
) -> None:
    fields = result.fields
    fields["supplier_name"] = whole_name(fields["supplier_name"], reading)
    fields["supplier_tax_id"] = settle_tax_id(answer, fields, reading)
    if settle_parties(answer, fields, reading, own_ids):
        result.reasons.append("SUPPLIER_CORRECTED")
    fields["supplier_name"] = whole_name(fields["supplier_name"], reading)
    number = fields["invoice_number"].value
    if number is not None and not any(c.isdigit() for c in str(number)):
        fields["invoice_number"] = NOT_FOUND  # belgenin başlığı veya türü
    elif in_address(answer, fields, reading):
        fields["invoice_number"] = UNPROVEN  # `Çınar Sok. No: 94/1`
    if reading.unsure_date(fields["issue_date"]):
        result.reasons.append("DATE_ORDER_UNCERTAIN")


def settle_tax_id(answer: Mapping[str, object], fields: Row, reading: Reading) -> FieldValue:
    """Satıcının numarası, satıcının adıyla aynı sütunda ve adın altında basılı olandır.

    Model alıcının numarasını veya sicil numarasını seçebilir; yerinden anlaşılmıyorsa alan boştur.
    """
    given = fields["supplier_tax_id"]
    places = reading.find_text(answer["buyer_name"]) if answer.get("buyer_name") else []
    names = {"buyer": (places[0][1][0].page, join(places[0][1]))} if places else {}
    evidence = fields["supplier_name"].evidence
    if evidence and evidence.page and evidence.bbox:
        names["supplier"] = evidence.page, evidence.bbox
    own: dict[str, FieldValue] = {}
    others: set[str] = set()
    for line in reading.lines:
        for part in segments(line):
            for token in part:
                text = token.text.strip(".,:;()")
                if not TAX_ID.fullmatch(text):
                    continue
                owner = owner_of(part, names)
                if owner == "supplier":
                    own.setdefault(text, reading.value(text, [token]))
                elif owner == "buyer":
                    others.add(text)
    misplaced = [
        value
        for text, value in own.items()
        for name in ("buyer_tax_id", "supplier_registry_number")
        if text in str(answer.get(name))
    ]
    if given.value is None:
        # Model numarayı okumuş ama alıcıya veya sicile yazmış olabilir.
        return misplaced[0] if len(misplaced) == 1 else given
    cleaned = bare_number(given)
    text = str(cleaned.value or "")
    if text and text not in others and not REGISTRY.fullmatch(text):
        return cleaned
    if len(own) == 1:
        return next(iter(own.values()))
    return UNPROVEN


def owner_of(part: Line, names: Mapping[str, tuple[int, BBox]]) -> str | None:
    """Adı bu satırın üstünde ve kenarı aynı hizada olan taraf; ikisi de öyleyse yakın olanı."""
    x0, y0, x1, _ = join(part)
    near: list[tuple[float, str]] = []
    for name, (page, box) in names.items():
        aside = min(abs(box[0] - x0), abs(box[2] - x1), abs(box[0] + box[2] - x0 - x1) / 2)
        if page == part[0].page and box[1] <= y0 and aside <= ALIGNED:
            near.append((y0 - box[1] + aside, name))
    return min(near)[1] if near else None


def bare_number(given: FieldValue) -> FieldValue:
    """`Örnek V.D. 1234567890` yazımından numara; `DE 123 456 789` bütün kalır."""
    words = str(given.value or "").split()
    first = next((i for i, word in enumerate(words) if any(c.isdigit() for c in word)), None)
    if first is None:
        return NOT_FOUND
    last = first
    while last + 1 < len(words) and any(c.isdigit() for c in words[last + 1]):
        last += 1
    if first and VAT_COUNTRY.fullmatch(words[first - 1]):
        first -= 1
    return given.model_copy(update={"value": " ".join(words[first : last + 1]).strip(".,:;()")})
