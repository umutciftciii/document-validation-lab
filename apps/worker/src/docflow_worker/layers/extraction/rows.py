"""Uzun tabloyu, modelin okuduğu birkaç satırın sütunlarından yola çıkarak tamamlar."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, replace
from itertools import pairwise
from statistics import median
from typing import Literal

from docflow_contracts.types import BBox, FieldValue, TableDefinition

from docflow_worker.layers.extraction.grounding import NOT_FOUND, NUMERIC, UNPROVEN, Row
from docflow_worker.layers.extraction.reading import (
    WIDE_GAP,
    Line,
    Number,
    Reading,
    Token,
    is_currency,
    join,
    segments,
)

type Span = tuple[float, float]
type Side = Literal["left", "right", "middle"]
SIDES: tuple[Side, ...] = ("left", "right", "middle")
REACH = 0.04  # sayfa genişliğine oranla
EDGE = 0.01  # sütunun hizasından sapma
# Satır yüksekliği cinsinden
LEADING = 0.6  # hücre içindeki iki satırın arası
OFF = 0.8  # hücrenin, satırın sayılarıyla hizasından sapması
SKIP = 0.2  # hiçbir hücreye girmeyen satırın bedeli
CELL_LINES = 8
ALIGNMENTS = ("middle", "top", "bottom")


def complete(
    lines: list[int],
    rows: list[Row],
    reading: Reading,
    table: TableDefinition,
    proven: Collection[int] = (),
) -> list[tuple[int, Row]]:
    """Modelin sütunlarını dolduran öbür satırlar eklenir.

    Toplam satırı kalem sanılmasın diye satırın metin sütunu ve bütün sayı sütunları dolu olmalıdır;
    en az iki sayı sütunu yoksa tablo olduğu gibi kalır. `proven`: sayıları birbirini doğrulayan
    satırlar; metni aynı satırda basılı olmasa da kalemdir.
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
        inside = named(line, left, right)
        if not inside and not (
            index in proven
            and beside(index, {n: spans[n] for n in numeric}, (left, right), reading)
        ):
            continue
        found = cells(index, {name: spans[name] for name in numeric}, reading)
        if len(found) == len(numeric):
            # Modelin hiçbir satırda bulamadığı sütun eklenen satırda da vardır ve boştur.
            row: Row = dict.fromkeys((c.name for c in table.columns), NOT_FOUND)
            row |= {name: reading.number_value(number) for name, number in found.items()}
            row[texts[0]] = UNPROVEN
            if inside:
                first = segments(inside)[0]
                row[texts[0]] = reading.text_value([*first, *continued(index, first, reading)])
            known[index] = row
    return sorted(known.items(), key=lambda item: item[0])


def named(line: Line, left: float, right: float) -> Line:
    """Satırın metin sütunundaki sözcükleri; `87.726,80 TRY` bir ad değildir."""
    inside = [t for t in line if t.box[0] >= left - 0.01 and t.box[2] <= right]
    words = [t.text for t in inside if not is_currency(t.text)]
    return inside if any(c.isalpha() for word in words for c in word) else []


def beside(
    index: int, numbers: dict[str, Span], column: tuple[float, float], reading: Reading
) -> bool:
    """Ortaya hizalı satırda metin, sayıların hemen üstünde veya altında kalabilir.

    Sayı taşıyan komşu satır başka bir kalem veya toplamdır.
    """
    line = reading.lines[index]
    for near in (index - 1, index + 1):
        other = reading.lines[near] if 0 <= near < len(reading.lines) else line
        if other is line or other[0].page != line[0].page or cells(near, numbers, reading):
            continue
        upper, lower = sorted((other, line), key=lambda item: item[0].middle)
        gap = join(lower)[1] - join(upper)[3]
        if gap <= LEADING * line[0].height and named(other, *column):
            return True
    return False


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


@dataclass(frozen=True)
class Part:
    """Metin sütunundaki tek satır. Yerler satır yüksekliği cinsindendir, sayfa eğikliği düşülür."""

    page: int
    top: float
    bottom: float
    tokens: Line
    following: Line  # aynı satırda, geniş boşluktan sonra gelenler


def settle_cells(
    lines: list[int], rows: list[Row], reading: Reading, table: TableDefinition
) -> list[tuple[int, Row]]:
    """Metin sütununu hücre hücre okur: çok satırlı metin kesilmez, komşu satıra kaymaz.

    Hücrenin üste, ortaya veya alta hizalı olduğu bütün tabloya birlikte bakılarak anlaşılır. Her
    satırın sayılarına karşılık bir hücre çıkmıyorsa tabloya dokunulmaz.
    """
    found = list(zip(lines, rows, strict=True))
    texts = [column.name for column in table.columns if column.type == "string"]
    numeric = [column.name for column in table.columns if column.type in NUMERIC]
    numbered = [i for i, row in enumerate(rows) if any(row[name].evidence for name in numeric)]
    if len(texts) != 1 or not numbered:
        return found
    used = tokens_of([rows[i][name] for i in numbered for name in numeric], reading)
    described = [tokens_of([row[texts[0]]], reading) - used for row in rows]
    places = {name: span for name in numeric if (span := span_of(name, rows))}
    shared: list[tuple[float, list[Line]]] = []
    for edge in text_edges([join(list(tokens)) for tokens in described if tokens], len(rows)):
        column = TextColumn(reading, edge, list(places.values()), used)
        anchors = [column.anchor([rows[i][name] for name in numeric]) for i in numbered]
        parts = column.parts(anchors)
        shared = [share for mode in ALIGNMENTS if (share := share_parts(anchors, parts, mode))]
        if shared:
            break
    else:
        return found
    read = [rows[i][texts[0]] for i in numbered]

    def misfit(share: tuple[float, list[Line]]) -> float:
        # Hizalar eşit tutuyorsa modelin okuduğu metinlere uyan bölüşüm seçilir.
        return share[0] + SKIP / 2 * sum(
            not starts_in(value, cell) for value, cell in zip(read, share[1], strict=True)
        )

    _, cells = min(shared, key=misfit)
    for i, cell in zip(numbered, cells, strict=True):
        rows[i][texts[0]] = reading.text_value(cell, rows[i][texts[0]].value)
    taken = {token for cell in cells for token in cell}
    return [
        item
        for i, item in enumerate(found)
        if i in numbered or not covered(item[1][texts[0]], taken)
    ]


def tokens_of(values: list[FieldValue], reading: Reading) -> set[Token]:
    """Değerlerin basılı olduğu sözcükler."""
    places = [(e.page, e.bbox) for value in values if (e := value.evidence) and e.bbox]
    return {
        token
        for line in reading.lines
        for token in line
        for page, (x0, y0, x1, y1) in places
        if token.page == page
        and x0 <= (token.box[0] + token.box[2]) / 2 <= x1
        and y0 <= token.middle <= y1
    }


def at_side(box: BBox, side: Side) -> float:
    return {"left": box[0], "middle": (box[0] + box[2]) / 2, "right": box[2]}[side]


def text_edges(boxes: list[BBox], rows: int) -> list[tuple[Side, float]]:
    """Metinlerin en az yarısının hizalandığı kenarlar; çoğunun hizalandığı önde, eşitlikte sol."""
    found: list[tuple[Side, list[float]]] = []
    for side in SIDES:
        edges = [at_side(box, side) for box in boxes]
        groups = [[other for other in edges if abs(edge - other) <= EDGE] for edge in edges]
        found.append((side, max(groups, key=len, default=[])))
    found.sort(key=lambda item: -len(item[1]))
    return [(side, median(edges)) for side, edges in found if edges and 2 * len(edges) >= rows]


class TextColumn:
    def __init__(
        self,
        reading: Reading,
        edge: tuple[Side, float],
        numbers: list[Span],
        used: set[Token],
    ) -> None:
        self._reading, self._numbers, self._used = reading, numbers, used
        self._side, self._edge = edge
        # Metin, iki yanındaki sayı sütunlarının arasındadır.
        ends = [right for _, right in numbers if right <= self._edge]
        self._left = self._edge if self._side == "left" else max(ends, default=0.0)
        self._right = min((left for left, _ in numbers if left > self._edge), default=1.0)
        self._height = median(token.height for line in reading.lines for token in line)
        slopes: dict[int, list[float]] = {}
        for line in reading.lines:
            width = line[-1].box[0] - line[0].box[0]
            if width > 0.4:
                slope = (line[-1].middle - line[0].middle) / width
                slopes.setdefault(line[0].page, []).append(slope)
        self._slopes = {page: median(found) for page, found in slopes.items()}

    def _flat(self, page: int, box: BBox) -> tuple[float, float]:
        lean = self._slopes.get(page, 0.0) * (box[0] + box[2]) / 2
        return (box[1] - lean) / self._height, (box[3] - lean) / self._height

    def anchor(self, values: list[FieldValue]) -> tuple[int, float]:
        """Satırın sayılarının sayfası ve dikey ortası."""
        places = [(e.page, e.bbox) for value in values if (e := value.evidence) and e.bbox]
        page = places[0][0] or 1
        return page, median(sum(self._flat(page, box)) / 2 for at, box in places if at == page)

    def parts(self, anchors: list[tuple[int, float]]) -> list[Part]:
        """Sütunun sol kenarında başlayan satırlar; tablo başlığı ve toplamlar dışarıda kalır."""
        found: list[Part] = []
        for page in sorted({page for page, _ in anchors}):
            first = min(y for at, y in anchors if at == page)
            last = max(y for at, y in anchors if at == page)
            kept: list[Part] = []
            over: tuple[Part, float] | None = None
            for line in (line for line in self._reading.lines if line[0].page == page):
                middle = sum(self._flat(page, join(line))) / 2
                if middle < first - 0.5 and self._heading(line):
                    over = (kept[-1], middle) if kept else None
                    kept = []
                    continue
                if middle > last + 0.5 and self._amounts(line):
                    break
                inside = [t for t in line if self._left - EDGE <= t.box[0]]
                inside = [
                    t for t in inside if t.box[2] <= self._right + EDGE and t not in self._used
                ]
                for part in segments(inside):
                    if abs(at_side(join(part), self._side) - self._edge) <= EDGE:
                        rest = inside[inside.index(part[-1]) + 1 :]
                        kept.append(Part(page, *self._flat(page, join(part)), part, rest))
                        break
            found += kept[1:] if over and kept and mirrored(*over, kept[0]) else kept
        edge = self._next_column(found, anchors) if self._side == "left" else 1.0 + EDGE
        cut = [(part, [t for t in part.tokens if t.box[0] < edge - EDGE / 2]) for part in found]
        return [replace(part, tokens=tokens) for part, tokens in cut if tokens]

    def _next_column(self, parts: list[Part], anchors: list[tuple[int, float]]) -> float:
        """Metne geniş boşluk bırakmadan bitişen sütunun (ör. ürün kodu) sol kenarı.

        Uzunlukları farklı metinlerin ardından, satırların çoğunda aynı yerde başlayan kelimedir.
        """
        beside = [
            part
            for part in parts
            if any(p == part.page and part.top - 0.5 <= y <= part.bottom + 0.5 for p, y in anchors)
        ]
        least = max(3, 0.6 * len(anchors))
        for edge in sorted({t.box[0] for p in beside for t in [*p.tokens, *p.following][1:]}):
            before = [
                left.box[2]
                for part in beside
                for left, right in pairwise([*part.tokens, *part.following[:1]])
                if abs(right.box[0] - edge) <= EDGE / 2
            ]
            crossed = any(
                t.box[0] < edge - EDGE / 2 and t.box[2] > edge
                for part in parts
                for t in part.tokens
            )
            if len(before) >= least and max(before) - min(before) > 2 * EDGE and not crossed:
                return edge
        return 1.0 + EDGE

    def _amounts(self, line: Line) -> bool:
        """Kalemlerden sonra gelen, sayı sütununda sayı taşıyan satır toplamdır."""
        return any(
            token.box[0] < right and token.box[2] > left and any(c.isdigit() for c in token.text)
            for token in line
            for left, right in self._numbers
        )

    def _heading(self, line: Line) -> bool:
        """Sayı sütununun üstünde sayı değil sözcük duruyor."""
        return any(
            token.box[0] < right
            and token.box[2] > left
            and not is_currency(token.text)
            and any(c.isalpha() for c in token.text)
            and not any(c.isdigit() for c in token.text)
            for token in line
            for left, right in self._numbers
        )


def share_parts(
    anchors: list[tuple[int, float]], parts: list[Part], mode: str
) -> tuple[float, list[Line]] | None:
    """Satırları sırayla hücrelere böler; sonuç, hizadan toplam sapma ve satır başına metindir.

    Her kaleme aralıksız en az bir satır düşer. Dışarıda bırakılan satır da sapma sayılır.
    """
    best: dict[int, tuple[float, list[Line]]] = {n: (n * SKIP, []) for n in range(len(parts) + 1)}
    for page, middle in anchors:
        following: dict[int, tuple[float, list[Line]]] = {}
        for start, (cost, cells) in best.items():
            for end in range(start + 1, min(start + CELL_LINES, len(parts)) + 1):
                block = parts[start:end]
                if block[0].page != page or (end - start > 1 and not joined(*block[-2:])):
                    break
                top = (block[0].top + block[0].bottom) / 2
                bottom = (block[-1].top + block[-1].bottom) / 2
                place = {"top": top, "bottom": bottom, "middle": (top + bottom) / 2}[mode]
                tokens = [token for part in block for token in part.tokens]
                if abs(place - middle) > OFF or not any(
                    c.isalpha() for t in tokens for c in t.text
                ):
                    continue
                total = cost + abs(place - middle)
                if end not in following or total < following[end][0]:
                    following[end] = total, [*cells, tokens]
        best = {}
        for end in range(len(parts) + 1):
            options = [following[end]] if end in following else []
            if end - 1 in best:
                options.append((best[end - 1][0] + SKIP, best[end - 1][1]))
            if options:
                best[end] = min(options, key=lambda option: option[0])
    return best.get(len(parts))


def mirrored(above: Part, middle: float, below: Part) -> bool:
    """İki satırlı sütun başlığı, tek satırlı başlıkların ortasına göre bakışımlıdır."""
    upper = middle - (above.top + above.bottom) / 2
    lower = (below.top + below.bottom) / 2 - middle
    return 0 < lower <= 1.5 and abs(upper - lower) <= 0.2


def joined(above: Part, below: Part) -> bool:
    return above.page == below.page and below.top - above.bottom <= LEADING


def starts_in(value: FieldValue, cell: Line) -> bool:
    evidence = value.evidence
    return not (evidence and evidence.bbox) or (
        cell[0].page == evidence.page and abs(cell[0].box[1] - evidence.bbox[1]) <= 0.001
    )


def covered(value: FieldValue, taken: set[Token]) -> bool:
    """Sayısız satırın metni başka bir kalemin hücresindeyse o satır ayrı kalem değildir."""
    evidence = value.evidence
    if not (evidence and evidence.bbox):
        return False
    x0, y0, x1, y1 = evidence.bbox
    return any(
        token.page == evidence.page
        and x0 <= (token.box[0] + token.box[2]) / 2 <= x1
        and y0 <= token.middle <= y1
        for token in taken
    )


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
