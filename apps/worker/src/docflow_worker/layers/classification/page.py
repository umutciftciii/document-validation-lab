"""İlk sayfanın satırları: başlık arayan ve modele soran yöntemlerin ortak girdisi."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from itertools import pairwise

from docflow_contracts.types import DocumentText, Word

WIDE_GAP = 1.4  # satır yüksekliği cinsinden; bundan geniş boşluk ayrı bir parçadır


@dataclass(frozen=True)
class Piece:
    """Bir satırda bitişik duran kelimeler."""

    text: str
    height: float


def plain(text: str) -> str:
    """Harf büyüklüğü, Türkçe işaret ve OCR'ın ı/i karışıklığı farkı kalmaz."""
    text = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in text if not unicodedata.combining(c))


def middle(word: Word) -> float:
    return (word.bbox[1] + word.bbox[3]) / 2


def height(word: Word) -> float:
    return word.bbox[3] - word.bbox[1]


def lines(text: DocumentText) -> list[list[Piece]]:
    """Yazısı olan ilk sayfa; tür orada yazar, sonraki sayfalar kalem ve koşul doludur."""
    words = next((page.words for page in text.pages if page.words), [])
    rows: list[list[Word]] = []
    for word in sorted(words, key=middle):
        # Eğik taramada satır, son eklenen değil en yakın kelimeyle sürer.
        if rows and middle(word) - middle(rows[-1][0]) < 0.5 * height(rows[-1][0]):
            rows[-1].append(word)
        else:
            rows.append([word])
    return [pieces(sorted(row, key=lambda w: w.bbox[0])) for row in rows]


def pieces(row: list[Word]) -> list[Piece]:
    groups = [[row[0]]]
    for before, word in pairwise(row):
        if word.bbox[0] - before.bbox[2] > WIDE_GAP * max(height(before), height(word)):
            groups.append([])
        groups[-1].append(word)
    return [Piece(" ".join(w.text for w in g), max(map(height, g))) for g in groups]
