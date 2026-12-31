"""Modelin yanıtını belgeye bağlar.

Yanıt yalnızca nereye bakılacağını söyler; değer, belgede bulunduğu yerden alınır. Belgede yeri
bulunamayan yanıt dolu dönmez: alan boş kalır, nedeni `extraction_failed` olur.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from docflow_contracts.types import (
    DocumentSchema,
    Extraction,
    FieldDefinition,
    FieldValue,
    TableDefinition,
)

from docflow_worker.layers.extraction.reading import Number, Reading, Token

NOT_FOUND = FieldValue.missing("not_found")
UNPROVEN = FieldValue.missing("extraction_failed")
NUMERIC = ("decimal", "integer")

type Row = dict[str, FieldValue]


@dataclass
class Grounded:
    """`lines`: her tablo satırının belgede bulunduğu satır; tablo satırlarıyla aynı sıradadır."""

    fields: Row
    tables: dict[str, list[Row]]
    lines: dict[str, list[int]] = field(default_factory=dict)

    def extraction(self) -> Extraction:
        return Extraction(fields=self.fields, tables=self.tables)


def empty(answer: object) -> bool:
    return answer is None or answer == ""


def ground(answer: Mapping[str, object], reading: Reading, schema: DocumentSchema) -> Grounded:
    result = Grounded(
        fields={
            item.name: ground_field(answer.get(item.name), reading, item) for item in schema.fields
        },
        tables={},
    )
    for table in schema.tables:
        rows = answer.get(table.name)
        found = ground_rows(rows if isinstance(rows, list) else [], reading, table)
        result.lines[table.name] = [line for line, _ in found]
        result.tables[table.name] = [row for _, row in found]
    return result


def ground_field(answer: object, reading: Reading, item: FieldDefinition) -> FieldValue:
    if empty(answer):
        return NOT_FOUND
    found: FieldValue | None = None
    if item.type in NUMERIC:
        wanted = reading.number(answer)
        places = [n for n in reading.numbers if n.value == wanted and not n.percent]
        # Tekrarlanan tutarın son geçtiği yer toplamlar bölümüdür.
        found = reading.number_value(places[-1]) if places else None
    elif item.type == "date":
        found = reading.find_date(answer)
    elif item.type == "currency":
        found = reading.find_currency(answer)
    elif item.type == "string":
        texts = reading.find_text(answer)
        found = reading.text_value(texts[0][1]) if texts else None
    return found or UNPROVEN


def ground_rows(
    answers: Sequence[object], reading: Reading, table: TableDefinition
) -> list[tuple[int, Row]]:
    """Satırlar belgedeki sırayla aranır; aynı değerleri taşıyan iki satır böylece karışmaz."""
    rows: list[tuple[int, Row]] = []
    start = 0
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        given = {c.name: answer[c.name] for c in table.columns if not empty(answer.get(c.name))}
        numbers = {
            c.name: value
            for c in table.columns
            if c.type in NUMERIC and c.name in given
            if (value := reading.number(given[c.name])) is not None
        }
        texts = {
            c.name: reading.find_text(given[c.name], start)
            for c in table.columns
            if c.type == "string" and c.name in given
        }
        line = row_line(numbers, texts, reading, start)
        if line is None:
            continue
        row: Row = dict.fromkeys((c.name for c in table.columns), NOT_FOUND)
        # Önce metinler: `Vida M8 2 adet` içindeki sayılar miktar sanılmaz.
        used: set[Token] = set()
        for name, places in texts.items():
            near = [place for place in places if abs(place[0] - line) <= 3]
            closest = min(near, key=lambda place: abs(place[0] - line), default=None)
            row[name] = reading.text_value(closest[1]) if closest else UNPROVEN
            used.update(closest[1] if closest else ())
        for column in table.columns:
            if column.name not in given or column.type == "string":
                continue
            if column.type in NUMERIC:
                number = row_number(numbers.get(column.name), reading, line, used)
                used.update(number.tokens if number else ())
                row[column.name] = reading.number_value(number) if number else UNPROVEN
            else:
                row[column.name] = ground_field(given[column.name], reading, column)
        rows.append((line, row))
        start = line + 1
    return rows


def row_line(
    numbers: Mapping[str, Decimal],
    texts: Mapping[str, list[tuple[int, list[Token]]]],
    reading: Reading,
    start: int,
) -> int | None:
    """Yanıttaki değerlerin en çoğunu taşıyan satır; eşitlikte ilk satır."""
    score: Counter[int] = Counter()
    for value in numbers.values():
        score.update({n.line for n in reading.numbers if n.line >= start and n.value == value})
    places = {line for found in texts.values() for line, _ in found}
    if not numbers:
        return min(places, default=None)

    def rank(line: int) -> tuple[float, int]:
        near = min((abs(place - line) for place in places), default=9)
        return score[line] + (1.5 if near == 0 else 1.0 if near <= 2 else 0.0), -line

    return max(score, key=rank, default=None)


def row_number(
    value: Decimal | None, reading: Reading, line: int, used: Collection[Token]
) -> Number | None:
    """Önce satırın kendisine, sonra bitişik satırlara bakılır."""
    places = [
        number
        for number in reading.numbers
        if number.value == value
        and abs(number.line - line) <= 1
        and not number.percent
        and not any(token in used for token in number.tokens)
    ]
    return min(places, key=lambda number: abs(number.line - line), default=None)
