"""Belgenin basılı başlığı: kısa, sayısız, belge adıyla biten ve sayfada öne çıkan yazı.

"Fatura No" ya da "faturanız gönderilecektir" başlık değildir; sözcüğün geçmesi tür söylemez.
"""

from __future__ import annotations

import re

from docflow_contracts.types import DocumentText

from docflow_worker.layers.classification.invoice import NAMES as INVOICE
from docflow_worker.layers.classification.invoice import NOT_INVOICE
from docflow_worker.layers.classification.page import Piece, lines, plain

# Türkçe ve İngilizce ticari belge adları, iyelik ekli biçimleriyle.
OTHERS = frozenset(
    {
        *("irsaliye", "irsaliyesi", "siparis", "siparisi", "emri", "teklif", "teklifi"),
        *("ekstre", "ekstresi", "makbuz", "makbuzu", "dekont", "dekontu", "sozlesme"),
        *("sozlesmesi", "protokol", "protokolu", "mektup", "mektubu", "tutanak", "tutanagi"),
        *("police", "policesi", "bordro", "bordrosu", "fis", "fisi", "form", "formu", "proforma"),
        *("beyanname", "beyannamesi", "rapor", "raporu", "order", "quotation", "quote"),
        *("estimate", "statement", "receipt", "note", "memo", "slip", "agreement", "contract"),
        *("certificate", "report"),
    }
)
COPIES = frozenset({"sureti", "suret", "asli", "kopyasi", "copy", "original"})
LONGEST = 5  # kelime
TOP = 25  # satır
LARGER = 1.25


def named(text: str) -> str | None:
    """Yazı bir belge adıysa türü. "Fatura - İrsaliye" faturadır, irsaliyenin de yerine geçer."""
    kinds = {name(part) for part in re.split(r"/|\s[-–]\s", text)}
    return "invoice" if kinds == {"invoice", "other"} else name(text)


def name(text: str) -> str | None:
    if ":" in text or any(c.isdigit() for c in text):
        return None
    words = re.findall(r"[a-z]+", re.sub(r"\be-", "", plain(text)))
    if "of" in words[1:]:  # "statement of account"
        words = words[: words.index("of", 1)]
    while words and words[-1] in COPIES:
        words.pop()
    if not words or len(words) > LONGEST:
        return None
    if words[-1] in OTHERS or (words[-1] in INVOICE and NOT_INVOICE & set(words)):
        return "other"
    return "invoice" if words[-1] in INVOICE else None


def labels(row: list[Piece], index: int) -> bool:
    """Sağında tek bir tarih ya da numara duran tek sözcük, o değerin etiketidir."""
    if " " in row[index].text or index + 1 == len(row):
        return False
    value = row[index + 1].text
    return " " not in value and any(c.isdigit() for c in value)


def title_type(text: DocumentText) -> str | None:
    """Başlık yoksa ya da eşit büyüklükte iki farklı belge adı varsa karar vermez."""
    heights: dict[str, float] = {}
    for row in lines(text)[:TOP]:
        if len(row) > 3:  # tablo başlığı
            continue
        for index, piece in enumerate(row):
            if labels(row, index):
                continue
            if (kind := named(piece.text)) is not None:
                heights[kind] = max(heights.get(kind, 0), piece.height)
    if not heights:
        return None
    best = max(heights, key=heights.__getitem__)
    rest = [height for kind, height in heights.items() if kind != best]
    return best if all(heights[best] >= LARGER * height for height in rest) else None
