"""Okunan metnin satırları, sayıları ve tarihleri; alan adı ve etiket bilmez.

Bir değer yalnızca buradaki yöntemlerle belgede bulunursa dolu döner (`grounding.py`).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

from docflow_contracts.types import BBox, DocumentText, Evidence, FieldValue, Word

CURRENCIES = {"tl": "TRY", "₺": "TRY", "lira": "TRY", "lirası": "TRY", "€": "EUR", "euro": "EUR"}
CURRENCIES |= {"avro": "EUR", "$": "USD", "dolar": "USD", "£": "GBP", "sterlin": "GBP"}
CURRENCIES |= {"us$": "USD", "c$": "CAD", "ca$": "CAD", "a$": "AUD", "au$": "AUD", "nz$": "NZD"}
CURRENCIES |= {"n$": "NAD", "r": "ZAR", "r$": "BRL", "hk$": "HKD", "s$": "SGD", "₹": "INR"}
CURRENCIES |= {"zł": "PLN", "₽": "RUB", "₴": "UAH", "₦": "NGN", "₪": "ILS", "₩": "KRW"}
# Birden çok ülkenin kullandığı simge, ancak ülkenin adı da belgede basılıysa kabul edilir.
SHARED = {
    "k": {"ZMW": "zambia", "PGK": "guinea", "MMK": "myanmar"},
    "kr": {"SEK": "sweden sverige", "NOK": "norway norge", "DKK": "denmark danmark"},
    "$": {"CAD": "canada", "AUD": "australia", "NZD": "zealand", "SGD": "singapore"},
}
MONTHS = {
    name: number
    for names in (
        "ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık",
        "january february march april may june july august september october november december",
    )
    for number, name in enumerate(names.split(), start=1)
}
NUMBER = re.compile(r"\(?-?\d[\d.,']*\)?-?")
# Tutara yapışık para birimi (₺1.250,00, TRY1.250,00) ve sayıya yapışık birim (1.250,00TL, 2,25Adet)
MARK_BEFORE = re.compile(r"^(?:[A-Za-z]{1,2}\$|[A-Za-z]{3}|TL|R|Rs|[₺€$£])(?=\d)")
MARK_AFTER = re.compile(r"(?<=\d)(?:[^\W\d_]{1,6}\.?|[₺€$£])$")
THOUSANDS = re.compile(r"\d{3}(?:[.,]\d{1,4})?")
DATES = (
    (re.compile(r"\b(\d{4})[-./](\d{1,2})[-./](\d{1,2})\b"), ("ymd",)),
    (re.compile(r"\b(\d{1,2}) ?[./-] ?(\d{1,2}) ?[./-] ?(\d{4}|\d{2})\b"), ("dmy", "mdy")),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[ .-]*([^\W\d]{3,})\.?[ ,-]*(\d{4})\b"), ("dmy",)),
    (re.compile(r"\b([^\W\d]{3,})\.?[ -]*(\d{1,2})(?:st|nd|rd|th)?[ ,-]+(\d{4})\b"), ("mdy",)),
)
DAY_MONTH = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](?:\d{4}|\d{2})\b")
TURKISH = re.compile("[ğĞşŞıİ]")
TURKISH_WORDS = 3  # bu harflerle yazılmış en az bu kadar farklı sözcük varsa belge Türkçedir
WRAPPED = re.compile(r"\d{1,4}[-./](?:\d{1,2}[-./])?")
INITIALS = re.compile(r"[^\W\d_]\.[^\W\d_]\.")
DOTLESS = str.maketrans("ıI", "iİ")
ASIDE = 0.01  # hizalı sayılan kenar farkı, sayfa genişliğine oranla
WIDE_GAP = 1.4  # satır yüksekliği cinsinden; bundan geniş boşluk yeni sütundur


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


@dataclass(frozen=True)
class Number:
    value: Decimal
    tokens: tuple[Token, ...]
    line: int
    percent: bool = False

    @property
    def left(self) -> float:
        return self.tokens[0].box[0]

    @property
    def right(self) -> float:
        return self.tokens[-1].box[2]


@dataclass(frozen=True)
class Digits:
    """Ayırıcıları çözülmüş yazım. `unclear`: 1.250 hem 1250 hem 1,25 olabilir."""

    plain: str
    decimal_mark: str | None = None
    unclear: str | None = None


def fold(text: str) -> str:
    """Karşılaştırma biçimi: küçük harf, aksansız, yalnızca harf ve rakam."""
    text = text.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if c.isalnum())


def continues(token: Token, rest: Token) -> bool:
    """Ayırıcıyla biten `token`ın hemen altındaki rakamlı devamı."""
    gap = rest.middle - token.middle
    return (
        token.text[-1:] in ("-", "/", ".")
        and token.text[:1].isalnum()
        and any(letter.isdigit() for letter in rest.text)
        and rest.page == token.page
        and 0.5 * token.height < gap < 2 * token.height
        and rest.box[0] < token.box[2]
        and token.box[0] < rest.box[2]
    )


def is_currency(text: str) -> bool:
    return text.lower() in CURRENCIES or text in CURRENCIES.values()


def without_mark(text: str) -> str:
    return MARK_AFTER.sub("", MARK_BEFORE.sub("", text))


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


def segments(line: Line) -> list[Line]:
    """Satırın geniş boşluklarla ayrılan parçaları."""
    parts: list[Line] = []
    for token in line:
        last = parts[-1][-1] if parts else token  # kısa çizginin kendi boyu yanıltır
        if parts and token.box[0] - last.box[2] <= WIDE_GAP * max(token.height, last.height):
            parts[-1].append(token)
        else:
            parts.append([token])
    return parts


def join(tokens: Sequence[Token]) -> BBox:
    x0, y0, x1, y1 = zip(*(token.box for token in tokens), strict=True)
    return min(x0), min(y0), max(x1), max(y1)


def sides_meet(a: BBox, b: BBox) -> bool:
    """İki kutunun sol kenarı, sağ kenarı veya ortası aynı hizada mı?"""
    middle = abs(a[0] + a[2] - b[0] - b[2]) / 2
    return min(abs(a[0] - b[0]), abs(a[2] - b[2]), middle) <= ASIDE


def digits(text: str) -> tuple[Digits, bool] | None:
    """Sayının ayırıcılarını biçiminden çözer; ikinci değer eksi işaretidir."""
    negative = text.startswith("(") or "-" in text
    text = text.strip("()-").replace("'", "").rstrip(".,")
    if not text or not text[0].isdigit():
        return None
    marks = [c for c in text if c in ".,"]
    if not marks:
        return Digits(text), negative
    last = marks[-1]
    whole, _, fraction = text.rpartition(last)
    plain = f"{re.sub('[.,]', '', whole)}.{fraction}"
    if len(set(marks)) == 2:
        return (Digits(plain, last), negative) if marks.count(last) == 1 else None
    if len(marks) > 1:
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", text):
            return Digits(plain.replace(".", ""), "." if last == "," else ","), negative
        # OCR ondalık virgülü nokta okuyabilir: 20.459.92
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+[.,]\d{2}", text):
            return Digits(plain), negative
        return None
    if len(fraction) == 3 and len(whole) <= 3 and whole != "0":
        return Digits(text, unclear=last), negative
    return Digits(plain, last), negative


def dates(text: str) -> list[str]:
    """Metindeki ilk tarihin olası okunuşları; 05/06/2026 iki tarih olabilir."""
    for pattern, orders in DATES:
        if not (match := pattern.search(text)):
            continue
        found = []
        for order in orders:
            part = dict(zip(order, match.groups(), strict=True))
            month = int(part["m"]) if part["m"].isdigit() else month_number(part["m"])
            year = int(part["y"]) + (2000 if len(part["y"]) == 2 else 0)
            try:
                found.append(date(year, month, int(part["d"])).isoformat())
            except ValueError:
                continue
        if found:
            return list(dict.fromkeys(found))
    return []


def month_number(name: str) -> int:
    short = fold(name)
    return next((n for full, n in MONTHS.items() if fold(full).startswith(short)), 0)


def plain(value: Decimal) -> str:
    """Sözleşmedeki sayı biçimi: üssüz, baştaki sıfırlar olmadan, basılı basamak sayısıyla."""
    text = format(value, "f")
    whole, dot, fraction = text.lstrip("-").partition(".")
    sign = "-" if value < 0 else ""
    return f"{sign}{whole.lstrip('0') or '0'}{dot}{fraction}"


def ocr_word(word: str, known: Sequence[str]) -> str:
    """OCR `ı` ile `i`yi karıştırır, `Ş` harfini küçük veya Romence okuyabilir (`A.ş.`, `Ști.`)."""
    word = word.replace("Ș", "Ş").replace("ș", "ş")
    if INITIALS.fullmatch(word):
        word = word.replace("i", "İ").upper()
    return next(
        (other for other in known if other.translate(DOTLESS) == word.translate(DOTLESS)), word
    )


class Reading:
    def __init__(self, text: DocumentText) -> None:
        self._sources = {page.number: page.source for page in text.pages}
        self.lines = [line for page in text.pages for line in lines_of(page.number, page.words)]
        self._folded = [[fold(token.text) for token in line] for line in self.lines]
        found = [item for index in range(len(self.lines)) for item in self._digits(index)]
        votes = Counter(
            item.decimal_mark
            for item, *_ in found
            if item.decimal_mark and len(item.plain.partition(".")[2]) == 2
        )
        self._decimal_mark = "." if votes["."] > votes[","] else ","
        self._day_first = self._date_order()
        self.numbers = [
            Number(self._decimal(item, negative), tokens, line, percent)
            for item, negative, tokens, line, percent in found
        ]

    def _digits(self, index: int) -> Iterator[tuple[Digits, bool, tuple[Token, ...], int, bool]]:
        line = self.lines[index]
        for position, token in enumerate(line):
            text = token.text.strip("*:;|")
            percent = "%" in text
            text = without_mark(text.replace("%", ""))
            if NUMBER.fullmatch(text) and (read := digits(text)):
                yield *read, (token,), index, percent
            if not re.fullmatch(r"-?\d{1,3}", text):
                continue
            # Binlikleri boşlukla ayrılmış sayı: 1 250,00
            parts = [token]
            for following in line[position + 1 :]:
                more = without_mark(following.text)
                near = following.box[0] - parts[-1].box[2] < WIDE_GAP * token.height
                if not (near and THOUSANDS.fullmatch(more)):
                    break
                parts.append(following)
                text += more
                if (read := digits(text)) and not read[0].unclear:
                    yield *read, tuple(parts), index, False

    def _decimal(self, item: Digits, negative: bool) -> Decimal:
        text = item.plain
        if item.unclear:
            text = text.replace(item.unclear, "." if item.unclear == self._decimal_mark else "")
        return -Decimal(text) if negative else Decimal(text)

    def number(self, answer: object) -> Decimal | None:
        """Yanıttaki sayı, belgedekilerle aynı kurallarla okunur."""
        if isinstance(answer, int | float) and not isinstance(answer, bool):
            return Decimal(str(answer))
        text = re.sub(r"[^\W\d_]+\.?|[₺€$£%\s]", "", str(answer))
        read = digits(text)
        return self._decimal(*read) if read else None

    def value(self, value: str, tokens: Sequence[Token]) -> FieldValue:
        """Kanıtıyla birlikte değer. Sayfa değiştiren metnin kutusu ilk sayfadaki bölümüdür."""
        page = tokens[0].page
        raw = " ".join(token.text for token in tokens)[:500]
        box = join([token for token in tokens if token.page == page])
        evidence = Evidence(source=self._sources[page], page=page, bbox=box, excerpt=raw)
        return FieldValue(value=value, raw_value=raw, evidence=evidence)

    def number_value(self, number: Number) -> FieldValue:
        return self.value(plain(number.value), number.tokens)

    def text_value(self, tokens: Sequence[Token], answer: object = None) -> FieldValue:
        """`answer`: OCR'ın karıştırdığı harfler için modelin yazımı; basılı metin kanıtta kalır."""
        words = [token.text for token in tokens]
        if self._sources[tokens[0].page] == "ocr":
            known = str(answer or "").split()
            words = [ocr_word(word, known) for word in words]
        # `: Kablo kanalı`: iki nokta etiketle değeri ayırır, değerin parçası değildir.
        text = words[0]
        for before, after, word in zip(tokens, tokens[1:], words[1:], strict=False):
            # Satır sonunda tireden bölünen kod birleşir: `SA-`, altında `64283`.
            split = before.text.endswith("-") and continues(before, after)
            text += word if split else f" {word}"
        text = text.lstrip(": ☐☒")
        # `Görükle, 01/08/2026`: virgül değeri sonrakinden ayırır.
        if answer is not None and not str(answer).rstrip().endswith((",", ";")):
            text = text.rstrip(",;")
        return self.value(text or words[0], tokens)

    def find_date(self, answer: object) -> FieldValue | None:
        wanted = dates(str(answer))
        best: tuple[int, FieldValue] | None = None
        for line in self.lines:
            for start in range(len(line)):
                for end in range(start + 1, min(len(line), start + 5) + 1):
                    printed = dates(" ".join(token.text for token in line[start:end]))
                    same = [day for day in wanted if day in printed]
                    if same and (best is None or end - start < best[0]):
                        # `05-06-2026`: sırayı belge söylüyorsa modelin seçimine bakılmaz.
                        known = self._day_first is not None and len(printed) == 2
                        day = printed[0 if self._day_first else 1] if known else same[0]
                        best = end - start, self.value(day, line[start:end])
        return best[1] if best else self._wrapped_date(wanted)

    def _wrapped_date(self, wanted: Sequence[str]) -> FieldValue | None:
        """Dar sütunda ikiye bölünen tarih: `18-01-`, altında `2026`."""
        for index, line in enumerate(self.lines):
            for token in line:
                if not WRAPPED.fullmatch(token.text):
                    continue
                below = (rest for after in self.lines[index + 1 : index + 3] for rest in after)
                for rest in below:
                    if not continues(token, rest):
                        continue
                    printed = dates(token.text + rest.text)
                    same = [day for day in wanted if day in printed]
                    if same:
                        known = self._day_first is not None and len(printed) == 2
                        day = printed[0 if self._day_first else 1] if known else same[0]
                        return self.value(day, [token, rest])
        return None

    def _date_order(self) -> bool | None:
        """Belgede gün aydan önce mi yazılıyor? Anlaşılmıyorsa `None`."""
        texts = [" ".join(token.text for token in line) for line in self.lines]
        pairs = [(int(a), int(b)) for text in texts for a, b in DAY_MONTH.findall(text)]
        words = {token.text for line in self.lines for token in line if TURKISH.search(token.text)}
        day = len(words) >= TURKISH_WORDS or any(a > 12 >= b for a, b in pairs)
        month = any(b > 12 >= a for a, b in pairs)
        return day if day != month else None

    def unsure_date(self, found: FieldValue) -> bool:
        """Gün ile ay yer değiştirebilir ve belge hangisinin önce yazıldığını göstermiyor."""
        return self._day_first is None and len(dates(found.raw_value or "")) > 1

    def find_currency(self, answer: object) -> FieldValue | None:
        text = str(answer).strip()
        code = CURRENCIES.get(text.lower(), text.upper())
        if not re.fullmatch("[A-Z]{3}", code):
            return None
        for token in (token for line in self.lines for token in line):
            mark = re.sub(r"[\d.,'()\-%:;]", "", token.text).replace("İ", "i").lower()
            countries = SHARED.get(mark, {}).get(code, "").split()
            printed = any(country in line for country in countries for line in self._folded)
            if (printed or CURRENCIES.get(mark, mark.upper()) == code) and self._clear(token):
                return self.value(code, [token])
        return self._only_currency()

    def _only_currency(self) -> FieldValue | None:
        """Model simgeyi yanlış adlandırabilir (N$ → NZD); tutarların yanında tek simge varsa odur.

        Birden çok ülkenin kullandığı simge ve belirsiz € tek başına yetmez.
        """
        found: dict[str, list[Token]] = {}
        unclear = 0
        for line in self.lines:
            for index, token in enumerate(line):
                near = line[max(index - 1, 0) : index + 2]
                if not any(re.search(r"\d[.,]\d\d(?!\d)", other.text) for other in near):
                    continue
                mark = re.sub(r"[\d.,'()\-%:;]", "", token.text).lower()
                if not self._clear(token):
                    unclear += 1
                elif mark in CURRENCIES and mark not in SHARED:
                    found.setdefault(CURRENCIES[mark], []).append(token)
        if len(found) != 1:
            return None
        [(code, tokens)] = found.items()
        # Aynı ₺ bir tutarda € okunmuş olabilir; öbür tutarların çoğunda ₺ varsa belge liradır.
        # Tek tük simge ise okuma hatası olabilir.
        return self.value(code, tokens[:1]) if len(tokens) >= 3 * max(unclear, 1) else None

    def _clear(self, token: Token) -> bool:
        """OCR'ın harf listesinde ₺ yoktur, onu € okuyabilir; Türkçe taramadaki € belirsizdir."""
        if "€" not in token.text or self._sources[token.page] != "ocr":
            return True
        letters = sum(c in "ğışĞİŞ" for line in self.lines for t in line for c in t.text)
        return letters < 3

    def find_text(self, answer: object, start: int = 0) -> list[tuple[int, list[Token]]]:
        """Harf ve rakamları aynı olan yerler. Yoksa, rakamları aynı kalan en yakın yazım."""
        wanted = fold(str(answer))
        if not wanted:
            return []
        lines = range(start, len(self.lines))
        exact = [
            (line, path)
            for line in lines
            for position in range(len(self.lines[line]))
            if self._folded[line][position]
            and (
                path := self._follow(
                    line, position, wanted, *[self.lines[line][position].box[0]] * 2
                )
            )
        ]
        if exact:
            return exact
        near = self._nearest(str(answer), wanted, lines)
        return [near] if near else []

    def _follow(
        self, line: int, position: int, wanted: str, left: float, start: float
    ) -> list[Token] | None:
        """Metni kelime kelime izler; satır biterse alt satırın aynı hizasından sürdürür.

        `left` ilk satırın, `start` bulunulan satırın başladığı yerdir.
        """
        token, text = self.lines[line][position], self._folded[line][position]
        if not wanted.startswith(text):
            return None
        rest = wanted[len(text) :]
        if not rest:
            return [token]
        is_last = position + 1 == len(self.lines[line])
        if not is_last and (path := self._follow(line, position + 1, rest, left, start)):
            return [token, *path]
        for below in range(line + 1, min(line + 4, len(self.lines))):
            for place, candidate in enumerate(self.lines[below]):
                if candidate.page != token.page:
                    return None
                aligned = (
                    abs(candidate.box[0] - left) < 0.03
                    or (is_last and place == 0)
                    or self._wraps((start, token.box[2]), below, place)
                )
                if aligned and self._folded[below][place]:
                    path = self._follow(below, place, rest, left, candidate.box[0])
                    if path:
                        return [token, *path]
        return None

    def _wraps(self, run: tuple[float, float], below: int, place: int) -> bool:
        """Ortaya veya sağa hizalı metinde alt satır başka yerden başlar, ama aynı sütundadır."""
        lower = next(p for p in segments(self.lines[below]) if self.lines[below][place] in p)
        x0, _, x1, _ = join(lower)
        return lower[0] is self.lines[below][place] and (
            abs(run[1] - x1) <= ASIDE or abs(sum(run) - x0 - x1) / 2 <= ASIDE
        )

    def _nearest(self, answer: str, wanted: str, lines: range) -> tuple[int, list[Token]] | None:
        """Model okuma hatasını düzeltmiş olabilir (`A..` → `A.Ş.`); belgedeki yazım kullanılır."""
        numerals = re.sub(r"\D", "", wanted)
        best, place = 0.84, None
        size = len(answer.split())
        for line in lines:
            folded = self._folded[line]
            for start in range(len(folded)):
                for end in range(start + 1, min(len(folded), start + size + 2) + 1):
                    text = "".join(folded[start:end])
                    if (
                        re.sub(r"\D", "", text) != numerals
                        or abs(len(text) - len(wanted)) > 0.25 * len(wanted) + 1
                    ):
                        continue
                    ratio = SequenceMatcher(None, text, wanted, autojunk=False).ratio()
                    if ratio > best:
                        best, place = ratio, (line, self.lines[line][start:end])
        return place
