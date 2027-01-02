"""Aynı biçimli iki değer karışmışsa örnek belgedeki yerine göre düzeltir.

Formda iki kişinin telefonu, faturada iki firmanın unvanı vardır. Örnekte değer hangi basılı
yazının altında, sağında ya da önünde duruyorsa yeni belgede de orada aranır. Modelin yanıtı
başka bir yerdeyse ve doğru yerde aynı biçimde tek bir değer varsa o alınır; yoksa yanıt kalır.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from difflib import SequenceMatcher
from typing import NamedTuple

from docflow_contracts.types import DocumentSchema, Example

from docflow_worker.layers.extraction.examples import answer as shown_answer
from docflow_worker.layers.extraction.reading import fold

# Yerleşimde sütunlar en az iki boşlukla ayrılır.
SEGMENT = re.compile(r"\S+(?: \S+)*")
BOXES = re.compile("[☐☒]")
ALIKE = 0.85  # taranmış belgede bir iki harf yanlış okunur
MAX_SEGMENTS = 400  # karşılaştırma parça sayısının karesiyle büyür


class Place(NamedTuple):
    """Değerin solundaki ve üstündeki basılı yazı. Boş: orada basılı yazı yoktur."""

    beside: str | None  # None: yazı belgede yineleniyor, yeri belirlemez
    above: str


class Segment(NamedTuple):
    line: int
    start: int
    end: int
    text: str
    label: str


def segments(layout: str) -> list[Segment]:
    found = []
    for number, line in enumerate(layout.split("\n")):
        for match in SEGMENT.finditer(line):
            head, colon, _ = match.group().partition(":")
            label = fold(head if colon else match.group())
            found.append(Segment(number, match.start(), match.end(), match.group(), label))
    return found


def alike(one: str, other: str) -> bool:
    if one == other:
        return True
    if min(len(one), len(other)) < 4 or re.findall(r"\d+", one) != re.findall(r"\d+", other):
        return False
    matcher = SequenceMatcher(None, one, other, autojunk=False)
    return (
        matcher.real_quick_ratio() >= ALIKE
        and matcher.quick_ratio() >= ALIKE
        and matcher.ratio() >= ALIKE
    )


def agree(one: Place, other: Place) -> bool:
    return all(alike(a or "", b or "") for a, b in zip(one, other, strict=True))


def shape(value: str) -> str:
    """`0500 000 28 66` ile `0500 000 67 11` aynı biçimdedir; rakamsız yazılar da öyle."""
    return re.sub(r"\d", "0", value) if re.search(r"\d", value) else ""


def same_kind(one: str, other: str) -> bool:
    """Rakam sayısına bakmaz: `SA-1234` ile `SA-28915` aynı türdendir, telefonla kimlik değildir."""
    return re.sub("0+", "0", shape(one)) == re.sub("0+", "0", shape(other))


def starts_with(part: Segment, label: str, words: int) -> bool:
    """Dar aralıkta etiket değerle tek parça olur: `kime HAYALİ YAPI`."""
    return alike(part.label, label) or alike(fold(" ".join(part.text.split()[:words])), label)


def values(rows: Iterable[object]) -> set[str]:
    return {fold(str(value)) for value in rows if value not in (None, "")}


class Page:
    def __init__(self, parts: list[Segment], other: list[Segment], known: Collection[str]) -> None:
        self.parts = parts
        # İki belgede de geçen yazı tasarımındır; iki yerde geçen yazı yer göstermez.
        self.printed: set[str] = set()
        self.heads: set[str] = set()
        for part in parts:
            label = part.label
            if len(label) < 2 or label.isdigit() or label in known or label in self.printed:
                continue
            words = len(part.text.partition(":")[0].split())
            theirs = sum(starts_with(x, label, words) for x in other)
            if theirs:
                self.printed.add(label)
                if theirs == 1 and sum(starts_with(x, label, words) for x in parts) == 1:
                    self.heads.add(label)

    def place(self, index: int, offset: int) -> Place:
        line, start, end, text, _ = self.parts[index]
        beside: str | None = fold(text[:offset])
        if not beside and index and self.parts[index - 1].line == line:
            label = self.parts[index - 1].label
            if label in self.printed:
                beside = label if label in self.heads else None
        for part in reversed(self.parts[:index]):
            over = part.line != line and part.start < end and start < part.end
            if over and part.label in self.heads:
                return Place(beside, part.label)
        return Place(beside, "")

    def find(self, value: str) -> list[Place]:
        whole = re.compile(rf"(?<!\w){re.escape(value)}(?!\w)")
        return [
            self.place(index, match.start())
            for index, part in enumerate(self.parts)
            if (match := whole.search(part.text) or whole.search(self.wrapped(index)))
            and match.start() < len(part.text)
        ]

    def wrapped(self, index: int) -> str:
        """Dar sütunda alt satıra taşan yazı, taştığı satırla birlikte."""
        part = self.parts[index]
        for below in self.parts[index + 1 :]:
            if below.line > part.line + 2:
                break
            if below.line > part.line and abs(below.start - part.start) <= 2:
                return f"{part.text} {below.text}"
        return part.text

    def at(self, wanted: Place, value: str) -> list[str]:
        """İstenen yerde, örnekteki değerle aynı biçimde duran değerler; yukarıdan aşağıya."""
        found = []
        for index, part in enumerate(self.parts):
            if BOXES.search(part.text):
                continue
            if part.label in self.printed and ":" not in part.text:
                starts = [0] if alike(part.label, fold(value)) else []
            else:
                starts = [0, *(match.end() for match in re.finditer(r"[\s:]+", part.text))]
            for offset in starts:
                text, before = part.text[offset:], fold(part.text[:offset])
                if before and not (wanted.beside and alike(before, wanted.beside)):
                    continue
                if shape(text) != shape(value) or not agree(self.place(index, offset), wanted):
                    continue
                found.append(text)
                break
        return found


def rows_of(answer: object) -> list[dict[str, object]]:
    return [row for row in answer if isinstance(row, dict)] if isinstance(answer, list) else []


def settled(
    answer: Mapping[str, object], layout: str, example: Example, schema: DocumentSchema
) -> dict[str, object]:
    result = dict(answer)
    new, old = segments(layout), segments(example.layout)
    if max(len(new), len(old)) > MAX_SEGMENTS:
        return result
    shown = shown_answer(example, schema)
    # Firmanın adı iki belgede aynı olabilir; değer etiket sayılmaz.
    known_values = values(shown.values())
    page, taught = Page(new, old, known_values), Page(old, new, known_values)
    cells = values(
        cell
        for table in schema.tables
        for row in rows_of(result.get(table.name))
        for cell in row.values()
    )
    for field in schema.fields:
        given, known = result.get(field.name), shown[field.name]
        if field.type != "string" or not isinstance(given, str) or not isinstance(known, str):
            continue
        if not given.strip() or not known.strip():
            continue
        places, wanted = page.find(given), taught.find(known)
        if len(wanted) != 1 or wanted[0].beside is None or not places:
            continue
        if same_kind(given, known) and any(agree(place, wanted[0]) for place in places):
            continue
        # İşaret kutuları yan yanadır; hangisinin seçildiğini yer değil işaret söyler.
        if any(BOXES.search(part.text) for part in new if given in part.text):
            continue
        # Firma adının altındaki `Nilüfer / BURSA` da rakamsızdır: örnekteki sıra belirler.
        rank = [known.startswith(text) for text in taught.at(wanted[0], known)]
        found = [text for text in page.at(wanted[0], known) if fold(text) not in cells]
        if found and any(rank) and (rank[0] or len(found) == 1):
            result[field.name] = found[0]
    return result
