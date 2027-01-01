"""Uzun tabloyu, modelin okuduğu birkaç satırın sütunlarından yola çıkarak tamamlar."""

from __future__ import annotations

from docflow_contracts.types import FieldValue, TableDefinition

from docflow_worker.layers.extraction.grounding import NOT_FOUND, NUMERIC, Row
from docflow_worker.layers.extraction.reading import (
    WIDE_GAP,
    Line,
    Number,
    Reading,
    is_currency,
    join,
    segments,
)

type Span = tuple[float, float]
REACH = 0.04  # sayfa genişliğine oranla


def complete(
    lines: list[int], rows: list[Row], reading: Reading, table: TableDefinition
) -> list[tuple[int, Row]]:
    """Modelin sütunlarını dolduran öbür satırlar eklenir.

    Toplam satırı kalem sanılmasın diye satırın metin sütunu ve bütün sayı sütunları dolu olmalıdır;
    en az iki sayı sütunu yoksa tablo olduğu gibi kalır.
    """
    known = dict(zip(lines, rows, strict=True))
    spans = {column.name: span for column in table.columns if (span := span_of(column.name, rows))}
    numeric = [c.name for c in table.columns if c.type in NUMERIC and c.name in spans]
    texts = [c.name for c in table.columns if c.type == "string" and c.name in spans]
    if len(numeric) < 2 or len(texts) != 1:
        return sorted(known.items(), key=lambda item: item[0])
    left = spans[texts[0]][0]
    right = min((spans[name][0] for name in numeric if spans[name][0] > left), default=1.0)
    for index, line in enumerate(reading.lines):
        if index in known:
            continue
        inside = [t for t in line if t.box[0] >= left - 0.01 and t.box[2] <= right]
        # `87.726,80 TRY` bir ad değildir; toplamlar yan yana basılmış olabilir.
        if not any(c.isalpha() for t in inside if not is_currency(t.text) for c in t.text):
            continue
        found = cells(index, {name: spans[name] for name in numeric}, reading)
        if len(found) == len(numeric):
            # Modelin hiçbir satırda bulamadığı sütun eklenen satırda da vardır ve boştur.
            row: Row = dict.fromkeys((c.name for c in table.columns), NOT_FOUND)
            row |= {name: reading.number_value(number) for name, number in found.items()}
            first = segments(inside)[0]
            row[texts[0]] = reading.text_value([*first, *continued(index, first, reading)])
            known[index] = row
    return sorted(known.items(), key=lambda item: item[0])


def finish_text(
    lines: list[int], rows: list[Row], reading: Reading, table: TableDefinition
) -> None:
    """Sayıları son satırına hizalanmış hücrede, metnin sayılarla aynı satırda kalan devamı eklenir.

    Model bu devamı (`Levha 12 mm` / `120x250`) komşu sütun sanabilir.
    """
    for line, row in zip(lines, rows, strict=True):
        for column in table.columns:
            value = row[column.name]
            evidence = value.evidence
            if column.type != "string" or not (evidence and evidence.bbox):
                continue
            x0, y0, x1, y1 = evidence.bbox
            for index in range(max(line - 2, 0), line + 1):
                # Dar sütunlu tabloda komşu hücre de aynı parçada olabilir; metin hizasından başlar.
                aligned = [t for t in reading.lines[index] if t.box[0] >= x0 - 0.01]
                for part in segments(aligned)[:1]:
                    box = join(part)
                    below = part[0].page == evidence.page and box[1] >= y1 - 0.3 * part[0].height
                    close = box[1] - y1 <= WIDE_GAP * part[0].height
                    if below and close and abs(box[0] - x0) <= 0.01:
                        x1, y1 = max(x1, box[2]), box[3]
                        more = " ".join(token.text for token in part)
                        raw = f"{evidence.excerpt} {more}"
                        evidence = evidence.model_copy(
                            update={"bbox": (x0, y0, x1, y1), "excerpt": raw}
                        )
                        row[column.name] = FieldValue(
                            value=f"{value.value} {more}", raw_value=raw, evidence=evidence
                        )
                        value = row[column.name]


def span_of(name: str, rows: list[Row]) -> Span | None:
    boxes = [e.bbox for row in rows if (e := row[name].evidence) and e.bbox]
    return (min(box[0] for box in boxes), max(box[2] for box in boxes)) if boxes else None


def cells(line: int, spans: dict[str, Span], reading: Reading) -> dict[str, Number]:
    """Her sayı en yakın sütununa yazılır.

    Örnek satırların sütunu dardır ve sayfa eğik olabilir; `2,25` bu yüzden `2`nin hizasını aşar.
    """

    def distance(number: Number, span: Span) -> float:
        return max(span[0] - number.right, number.left - span[1], 0.0)

    found: dict[str, Number] = {}
    for number in reading.numbers:
        if number.line != line or number.percent:
            continue
        name = min(spans, key=lambda name: distance(number, spans[name]))
        gap = distance(number, spans[name])
        if gap > REACH:
            continue
        # Boşluklu yazılan binlikte uzun okuma (1 250,00) kısasından (1) önce gelir.
        rank = (gap, -len(number.tokens))
        held = found.get(name)
        if held is None or rank < (distance(held, spans[name]), -len(held.tokens)):
            found[name] = number
    return found


def continued(index: int, first: Line, reading: Reading) -> Line:
    """Alt satıra taşan metin: aynı hizada başlar, hemen altındadır ve sayı sütunu yoktur."""
    more: Line = []
    above = first[-1]
    for line in reading.lines[index + 1 : index + 3]:
        head = line[0]
        if (
            head.page != above.page
            or abs(head.box[0] - first[0].box[0]) > 0.01
            or head.box[1] - above.box[3] > 0.5 * WIDE_GAP * head.height
            or len(segments(line)) > 1
        ):
            break
        more += line
        above = line[-1]
    return more
