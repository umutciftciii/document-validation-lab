"""Bütün yöntemlerin çıktısının geçtiği ortak, kural tabanlı fatura çıkarıcısı.

Okunmayan değer tahmin edilmez ve toplamlardan hesaplanmaz. Etiket sözlüğü yalnızca ayar setindeki
görünümlerin etiketlerini içerir; kör setin etiketleri buraya eklenmez, yoksa set
kör olmaktan çıkar.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from itertools import pairwise
from statistics import median

from docflow_contracts.types import (
    BBox,
    DocumentSchema,
    DocumentText,
    Evidence,
    Extraction,
    FieldValue,
    Word,
)

LABELS: dict[str, tuple[str, ...]] = {
    "title": ("fatura", "e-arşiv fatura", "invoice"),
    "tax_id": ("vkn", "vergi no", "tax id"),
    "buyer": ("sayın", "alıcı", "bill to"),
    "invoice_number": ("fatura no", "belge no", "seri/sıra no", "invoice no"),
    "issue_date": ("fatura tarihi", "düzenleme tarihi", "tarih", "invoice date"),
    "subtotal": ("vergi hariç tutar", "ara toplam", "kdv matrahı", "subtotal"),
    "tax_total": ("hesaplanan kdv", "kdv toplamı", "total vat"),
    "total": ("vergiler dahil toplam", "genel toplam", "total incl vat"),
    "withholding_total": ("kdv tevkifatı", "vat withheld"),
    "payable_total": ("ödenecek tutar", "ödenecek", "amount due"),
    # Alan değildir; benzer etiketlerin karışmaması için tanınır.
    "other": (
        "vade tarihi",
        "due date",
        "sipariş no",
        "purchase order",
        "mal hizmet toplam tutarı",
        "gross amount",
        "toplam iskonto",
        "total discount",
    ),
}
COLUMNS: dict[str, tuple[str, ...]] = {
    "index": ("sıra", "#"),
    "description": ("mal / hizmet", "description"),
    "quantity": ("miktar", "qty"),
    "unit_price": ("birim fiyat", "unit price"),
    "discount": ("iskonto", "discount"),
    "vat_rate": ("kdv", "vat"),
    "line_total": ("tutar", "amount"),
}
TOTALS = ("subtotal", "tax_total", "total", "withholding_total", "payable_total")
CURRENCIES = {"tl": "TRY", "try": "TRY", "₺": "TRY", "eur": "EUR", "€": "EUR"}
CURRENCIES |= {"usd": "USD", "$": "USD", "gbp": "GBP", "£": "GBP"}
MONTHS = {
    name: number
    for names in (
        "ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık",
        "january february march april may june july august september october november december",
    )
    for number, name in enumerate(names.split(), start=1)
}
AMOUNT = re.compile(r"-?\d{1,3}(?:[.,]\d{3})*[.,]\d{2}|-?\d+[.,]\d{2}")
NUMBER = re.compile(r"-?\d[\d.,]*")


def fold(text: str) -> str:
    """Karşılaştırma biçimi: küçük harf, aksansız, noktalamasız."""
    text = text.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w#%]+", " ", plain).split())


def similar(text: str, label: str) -> bool:
    if text == label:
        return True
    # Kısa etikette tek harf başka bir kelime demektir (tarih, tutar, vat).
    if min(len(text), len(label)) < 6 or text[0] != label[0]:
        return False
    return SequenceMatcher(None, text, label, autojunk=False).ratio() >= 0.88


def folded(labels: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    pairs = [
        (fold(text).replace(" ", ""), name) for name, texts in labels.items() for text in texts
    ]
    return sorted(pairs, key=lambda pair: -len(pair[0]))


FIELD_LABELS, COLUMN_LABELS = folded(LABELS), folded(COLUMNS)


@dataclass(frozen=True)
class Token:
    text: str
    page: int
    box: BBox

    @property
    def middle(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


type Line = list[Token]
type Reading = Callable[[Line], FieldValue | None]


@dataclass(frozen=True)
class Label:
    name: str
    line: int
    start: int
    end: int  # hariç


def split_label(word: Word) -> list[Word]:
    """`VKN:1234567890` iki kelimedir; bazı motorlar aradaki boşluğu yutar."""
    label, colon, value = word.text.partition(":")
    if not (label and value):
        return [word]
    x0, y0, x1, y1 = word.bbox
    middle = x0 + (x1 - x0) * (len(label) + 1) / len(word.text)
    return [
        Word(text=label + colon, bbox=(x0, y0, middle, y1)),
        Word(text=value, bbox=(middle, y0, x1, y1)),
    ]


def lines_of(number: int, words: Sequence[Word]) -> list[Line]:
    """Dikey ortası yakın kelimeler aynı satırdadır; eğik sayfada satır komşudan komşuya izlenir."""
    lines: list[Line] = []
    parts = [part for word in words for part in split_label(word)]
    for word in sorted(parts, key=lambda word: word.bbox[0]):
        token = Token(word.text, number, word.bbox)
        best = min(lines, key=lambda line: abs(line[-1].middle - token.middle), default=None)
        reach = 0.5 * max(token.height, best[-1].height if best else 0)
        if best is not None and abs(best[-1].middle - token.middle) <= reach:
            best.append(token)
        else:
            lines.append([token])
    return sorted(lines, key=lambda line: line[0].middle)


def find_labels(line: Line, index: int, labels: list[tuple[str, str]]) -> list[Label]:
    """Uzun etiket önce yer kapar: `Vade Tarihi` içindeki `Tarihi` ayrı etiket olmaz."""
    texts = [fold(token.text).replace(" ", "") for token in line]
    taken: set[int] = set()
    found = []
    for label, name in labels:
        for start in range(len(line)):
            # Motorlar kelimeleri farklı böler; boşluksuz metin, uzunluğu tutana kadar uzatılır.
            text, end = texts[start], start + 1
            while end < len(line) and len(text) < len(label) - 1:
                text, end = text + texts[end], end + 1
            span = set(range(start, end))
            if (
                texts[start]
                and similar(text, label)
                and not taken & span
                and close(line[start:end])
            ):
                taken |= span
                found.append(Label(name, index, start, end))
    return sorted(found, key=lambda label: label.start)


def close(tokens: Sequence[Token]) -> bool:
    """Kutular sayfanın enine ve boyuna oranlıdır; 1,8 A4'te yaklaşık 1,3 satır yüksekliğidir."""
    return all(b.box[0] - a.box[2] < 1.8 * max(a.height, b.height) for a, b in pairwise(tokens))


def join(tokens: Sequence[Token]) -> BBox:
    x0, y0, x1, y1 = zip(*(token.box for token in tokens), strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def parse_date(text: str) -> str | None:
    found: tuple[int, int, int] | None = None
    if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        found = int(m[1]), int(m[2]), int(m[3])
    elif m := re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", text):
        found = int(m[3]), int(m[2]), int(m[1])
    elif m := re.search(r"\b(\d{1,2}) (\w+) (\d{4})\b", text):
        month = {fold(name): number for name, number in MONTHS.items()}.get(fold(m[2]))
        found = (int(m[3]), month, int(m[1])) if month else None
    try:
        return date(*found).isoformat() if found else None
    except ValueError:
        return None


class RuleExtractor:
    version = "rules-1"

    def extract(self, text: DocumentText, schema: DocumentSchema) -> Extraction:
        return Reader(text).extraction(schema)


class Reader:
    def __init__(self, text: DocumentText) -> None:
        self.sources = {page.number: page.source for page in text.pages}
        self.lines = [line for page in text.pages for line in lines_of(page.number, page.words)]
        self.labels = [
            label
            for index, line in enumerate(self.lines)
            for label in find_labels(line, index, FIELD_LABELS)
        ]
        self.decimal = self._decimal()

    def _decimal(self) -> str:
        """Ondalık ayırıcı belgenin tutarlarından anlaşılır; `1.234` tek başına belirsizdir."""
        votes = Counter(
            token.text[-3] for line in self.lines for token in line if AMOUNT.fullmatch(token.text)
        )
        return "." if votes["."] > votes[","] else ","

    # --- Değer okuma ---

    def number(self, text: str) -> str | None:
        if not NUMBER.fullmatch(text):
            return None
        thousands = "." if self.decimal == "," else ","
        whole, _, fraction = text.partition(self.decimal)
        if thousands in whole and not re.fullmatch(r"-?\d{1,3}([.,]\d{3})+", whole):
            return None
        if not re.fullmatch(r"\d*", fraction) or (self.decimal in text and not fraction):
            return None
        whole = whole.replace(thousands, "")
        sign = "-" if whole.startswith("-") else ""
        whole = whole.lstrip("-").lstrip("0") or "0"
        return f"{sign}{whole}.{fraction}" if fraction else f"{sign}{whole}"

    def found(self, value: str, tokens: Sequence[Token]) -> FieldValue:
        raw = " ".join(token.text for token in tokens)
        page = tokens[0].page
        evidence = Evidence(
            source=self.sources[page], page=page, bbox=join(tokens), excerpt=raw[:500]
        )
        return FieldValue(value=value, raw_value=raw, evidence=evidence)

    def right(self, label: Label) -> Line:
        """Etiketin sağında, sıradaki etikete kadar olan kelimeler."""
        line = self.lines[label.line]
        stops = [o.start for o in self.labels if o.line == label.line and o.start >= label.end]
        return line[label.end : min(stops, default=len(line))]

    def below(self, label: Label) -> Line:
        """Etiketin hemen altında, sıradaki etiketin hizasına kadar olan kelimeler."""
        line = self.lines[label.line]
        own = line[label.start : label.end]
        after = [t.box[0] for t in line[label.end :]]
        left = own[0].box[0] - own[0].height
        right = min(after, default=2.0) - 0.002
        for candidate in self.lines[label.line + 1 : label.line + 4]:
            if candidate[0].page != own[0].page:
                break
            inside = [t for t in candidate if left <= t.box[0] < right]
            if inside and min(t.middle for t in inside) - own[0].middle < 3.5 * own[0].height:
                return inside
        return []

    # --- Alanlar ---

    def extraction(self, schema: DocumentSchema) -> Extraction:
        rows, end = self.table()
        fields = {
            "supplier_name": self.supplier_name(),
            "supplier_tax_id": self.tax_id(),
            "invoice_number": self.pick("invoice_number", self.as_number),
            "issue_date": self.pick("issue_date", self.as_date),
        }
        for name in TOTALS:
            fields[name] = self.pick(name, self.as_amount, after=end, last=True)
        fields["currency"] = self.currency(end)
        total, payable = fields["total"], fields["payable_total"]
        if (
            fields["withholding_total"].value is None
            and total.value
            and (total.value == payable.value)
        ):
            fields["withholding_total"] = FieldValue.missing("not_applicable")
        known = {definition.name for definition in schema.fields}
        return Extraction(
            fields={name: value for name, value in fields.items() if name in known},
            tables={"line_items": rows},
        )

    def pick(self, name: str, read: Reading, *, after: int = -1, last: bool = False) -> FieldValue:
        labels = [label for label in self.labels if label.name == name and label.line > after]
        for label in reversed(labels) if last else labels:
            for tokens in (self.right(label), self.below(label)):
                if (value := read(tokens)) is not None:
                    return value
        return FieldValue.missing("illegible" if labels else "not_found")

    def as_number(self, tokens: Line) -> FieldValue | None:
        head = tokens[:1]
        if head and len(re.findall(r"\d", head[0].text)) >= 3:
            return self.found(head[0].text.strip(":.,"), head)
        return None

    def as_date(self, tokens: Line) -> FieldValue | None:
        for size in (1, 3):
            value = parse_date(" ".join(token.text for token in tokens[:size]))
            if value is not None:
                return self.found(value, tokens[:size])
        return None

    def as_amount(self, tokens: Line) -> FieldValue | None:
        for token in tokens:
            if AMOUNT.fullmatch(token.text) and (value := self.number(token.text)) is not None:
                return self.found(value, [token])
        return None

    def buyer_line(self) -> int:
        lines = [label.line for label in self.labels if label.name == "buyer"]
        return min(lines, default=len(self.lines))

    def tax_id(self) -> FieldValue:
        """Yalnızca alıcı bölümünden önceki numara satıcınındır."""
        limit = self.buyer_line()
        labels = [x for x in self.labels if x.name == "tax_id" and x.line < limit]
        for label in labels:
            for token in self.right(label)[:1]:
                text = token.text.strip(":.,")
                if re.fullmatch(r"[A-Z]{0,3}\d{8,12}", text):
                    return self.found(text, [token])
        return FieldValue.missing("illegible" if labels else "not_found")

    def supplier_name(self) -> FieldValue:
        """Alıcı bölümünden önceki, başlık olmayan en büyük yazı."""
        best: tuple[float, Line] | None = None
        for index, line in enumerate(self.lines[: self.buyer_line()]):
            if line[0].page != 1:
                break
            spans = [x for x in self.labels if x.line == index]
            taken = {i for x in spans for i in range(x.start, x.end)}
            rest = [token for i, token in enumerate(line) if i not in taken]
            for part in segments(rest):
                if sum(len(re.findall(r"[^\W\d]", token.text)) for token in part) < 4:
                    continue
                size = median(token.height for token in part)
                if best is None or size > best[0] * 1.1:
                    best = (size, part)
        if best is None:
            return FieldValue.missing("not_found")
        return self.found(" ".join(token.text for token in best[1]), best[1])

    def currency(self, after: int) -> FieldValue:
        """Toplamların yanındaki birim; satırlar uyuşmuyorsa en sık geçen."""
        seen = [
            (CURRENCIES[text], token)
            for line in self.lines[after + 1 :]
            for token in line
            if (text := token.text.lower().strip(".,:")) in CURRENCIES
        ]
        if not seen:
            return FieldValue.missing("not_found")
        [(code, _)] = Counter(code for code, _ in seen).most_common(1)
        return self.found(code, [next(t for c, t in reversed(seen) if c == code)])

    # --- Kalemler ---

    def table(self) -> tuple[list[dict[str, FieldValue]], int]:
        """Satırlar ve tablonun son satırının sırası (tablo yoksa -1)."""
        rows: list[dict[str, FieldValue]] = []
        columns: list[tuple[str, BBox]] = []
        current: tuple[Line, dict[str, FieldValue]] | None = None
        end = -1
        stops = {label.line for label in self.labels if label.name in (*TOTALS, "other")}

        def close_row() -> None:
            nonlocal current
            if current is not None:
                tokens, cells = current
                if tokens:
                    text = " ".join(token.text for token in tokens)
                    cells["description"] = self.found(text, tokens)
                rows.append(cells)
            current = None

        previous: Token | None = None
        for index, line in enumerate(self.lines):
            header = find_labels(line, index, COLUMN_LABELS)
            names = {label.name for label in header}
            if len(names) >= 3 and "description" in names:
                close_row()
                columns = [(x.name, join(line[x.start : x.end])) for x in header]
                end, previous = index, None
                continue
            if not columns:
                continue
            if index in stops or (previous is not None and previous.page != line[0].page):
                close_row()
                columns = []
                continue
            cells = self.assign(line, columns)
            total = cells.get("line_total")
            description = cells.pop("description", [])
            if total is not None and self.as_amount(total) is not None:
                close_row()
                values = {}
                for name in ("quantity", "unit_price", "line_total"):
                    tokens = cells.get(name, [])
                    value = self.number(tokens[0].text) if len(tokens) == 1 else None
                    if value is not None:
                        values[name] = self.found(value, tokens)
                    else:
                        values[name] = FieldValue.missing("illegible" if tokens else "not_found")
                current = (description, values)
            elif current is not None and description and not any(cells.values()):
                gap = line[0].middle - (previous.middle if previous else 0)
                if gap > 2.5 * line[0].height:
                    close_row()
                    columns = []
                    continue
                current[0].extend(description)
            else:
                continue
            previous, end = line[0], index
        close_row()
        for row in rows:
            row.setdefault("description", FieldValue.missing("not_found"))
        return rows, end

    def assign(self, line: Line, columns: list[tuple[str, BBox]]) -> dict[str, Line]:
        """Açıklama ve sıra sola, sayılar sağa yaslıdır; kelime en yakın hizaya verilir."""
        cells: dict[str, Line] = {}
        order = [name for name, _ in columns]
        place = order.index("description")
        left = dict(columns)["description"][0]
        following = columns[place + 1][1] if place + 1 < len(columns) else (1.0, 0, 1.0, 0)
        for token in line:
            numeric = NUMBER.fullmatch(token.text.strip("%")) is not None
            nearest = min(
                columns,
                key=lambda column: abs(
                    column[1][0] - token.box[0]
                    if column[0] in ("index", "description")
                    else column[1][2] - token.box[2]
                ),
            )[0]
            inside = left - 0.01 <= token.box[0] and token.box[2] < following[0]
            if inside and not (
                numeric and nearest != "description" and not cells.get("description")
            ):
                nearest = "description"
            elif not numeric:
                nearest = "description" if token.box[0] < following[2] else nearest
            cells.setdefault(nearest, []).append(token)
        return cells


def segments(tokens: Iterable[Token]) -> list[Line]:
    parts: list[Line] = []
    for token in tokens:
        if parts and close([parts[-1][-1], token]):
            parts[-1].append(token)
        else:
            parts.append([token])
    return parts
