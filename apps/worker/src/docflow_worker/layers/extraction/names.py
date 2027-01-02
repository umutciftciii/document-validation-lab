"""Satıra bölünmüş şirket unvanını bütünler.

Sonraki satır, ancak satır sonunda yer kalmadığı için aşağı inmişse unvanın devamıdır.
"""

from __future__ import annotations

from docflow_contracts.types import FieldValue

from docflow_worker.layers.extraction.reading import Line, Reading, fold, join, segments

LEGAL_END = frozenset(["as", "sti", "sirketi"])
LEGAL_FORM = frozenset(["ltd", "san", "tic", "ve", "limited", "anonim"]) | LEGAL_END
SIDE = 0.01  # hizalı sayılan kenar farkı, sayfa genişliğine oranla
CLOSE = 0.5  # unvanın iki satırı arasındaki en geniş boşluk, satır yüksekliği cinsinden
MORE_LINES = 2
COLUMN_GAP = 1.5
COLUMN_LINES = 4
REST_WORDS = 2


def whole_name(given: FieldValue, reading: Reading) -> FieldValue:
    places = reading.find_text(given.raw_value) if given.raw_value else []
    if not places:
        return given
    words = own_column(places[0][1])
    parts = [
        part for line in reading.lines if line[0].page == words[0].page for part in segments(line)
    ]
    for _ in range(MORE_LINES):
        upper = next(part for part in parts if words[-1] in part)
        lower = next((part for part in parts if follows(upper, part)), None)
        if words[-1] is not upper[-1] or fold(words[-1].text) in LEGAL_END or lower is None:
            break
        if not continues(upper, lower, column(lower, parts)):
            break
        words = [*words, *lower]
    for _ in range(MORE_LINES):
        lower = next(part for part in parts if words[0] in part)
        upper = next((part for part in parts if follows(part, lower)), lower)
        if words[0] is not lower[0] or upper is lower or fold(upper[-1].text) in LEGAL_END:
            break
        if not (is_name(upper) and is_rest(words) and was_full(upper, lower, column(lower, parts))):
            break
        words = [*upper, *words]
    return given if words == places[0][1] else reading.text_value(words, given.value)


def own_column(tokens: Line) -> Line:
    """Yan sütunun alt satırından alınmış sözcükler atılır."""
    rows: list[Line] = []
    for token in tokens:
        if rows and abs(rows[-1][-1].middle - token.middle) <= 0.5 * token.height:
            rows[-1].append(token)
        else:
            rows.append([token])
    kept = rows[:1]
    for row in rows[1:]:
        if not beneath(kept[-1], row):
            break
        kept.append(row)
    return [token for row in kept for token in row]


def beneath(upper: Line, lower: Line) -> bool:
    a, b = join(upper), join(lower)
    middle = abs(a[0] + a[2] - b[0] - b[2]) / 2
    return min(abs(a[0] - b[0]), abs(a[2] - b[2]), middle) <= SIDE


def follows(upper: Line, lower: Line, close: float = CLOSE) -> bool:
    a, b, size = join(upper), join(lower), upper[0].height
    return b[1] - a[1] > size / 2 and b[1] - a[3] <= close * size and beneath(upper, lower)


def is_name(part: Line) -> bool:
    return not any(c.isdigit() or c == ":" for token in part for c in token.text)


def is_rest(words: Line) -> bool:
    """`Yayıncılık A.Ş.` kadar kısa unvanın başı üst satırda kalmış olabilir."""
    return sum(fold(token.text) not in LEGAL_FORM for token in words) <= REST_WORDS


def continues(upper: Line, lower: Line, rows: list[Line]) -> bool:
    if not is_name(lower):
        return False
    if all(fold(token.text) in LEGAL_FORM for token in lower):
        return True
    # Adres de dolu satırın altından başlayabilir; unvan ya şirket türüyle biter
    # ya da adresten büyük yazılmıştır.
    ends = fold(lower[-1].text) in LEGAL_END
    return was_full(upper, lower, rows) and (ends or stands_out(upper, rows))


def column(part: Line, parts: list[Line]) -> list[Line]:
    """Parça ve altında kesintisiz süren satırlar."""
    rows = [part]
    while len(rows) < COLUMN_LINES:
        found = next((other for other in parts if follows(rows[-1], other, COLUMN_GAP)), None)
        if found is None:
            break
        rows.append(found)
    return rows


def was_full(upper: Line, lower: Line, rows: list[Line]) -> bool:
    """Alt satırın ilk sözcüğü üst satıra sığmaz mıydı? Genişliği sütunun satırları gösterir."""
    left, _, right, _ = join(upper)
    widths = [join(row)[2] - join(row)[0] for row in rows]
    word = lower[0].box[2] - lower[0].box[0]
    space = word / len(lower[0].text) / 2
    return right - left + space + word > max([right - left, *widths])


def stands_out(upper: Line, rows: list[Line]) -> bool:
    """İki satır aynı boyda, altındaki adres onlardan küçük mü?"""
    size = upper[0].height
    same = abs(rows[0][0].height / size - 1) <= 0.05
    return same and len(rows) > 1 and rows[1][0].height <= 0.9 * size
