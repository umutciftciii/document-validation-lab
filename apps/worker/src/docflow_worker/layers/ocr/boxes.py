"""İşaret kutuları: formdaki küçük kareler ve içlerinin dolu olup olmadığı.

Metin okuyucu kutuyu görmez; "Evet ☒ Hayır ☐" ona "Evet Hayır"dır. Kutu, yanındaki yazıyla birlikte
okunsun diye kelime gibi verilir. Kapalı süreçte çalışır.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CHECKED, EMPTY = "☒", "☐"
# Kutunun kenarı, sayfa genişliğine göre: A4'te 1,7 - 6,3 mm
SMALLEST, LARGEST = 0.008, 0.03
FILLED = 0.12  # boş kutunun içi temizdir; çarpı veya tik alanın dörtte birinden çoğunu kaplar

# Kenarın aranacağı kalınlık, çizilmiş payı en az, çevredeki lekenin payı en çok
SURE, LIKELY = (0.12, 0.95, 0.08), (0.15, 0.8, 0.25)


@dataclass(frozen=True)
class Square:
    left: int
    top: int
    width: int
    height: int
    checked: bool

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def like(self, other: Square) -> bool:
        return abs(self.width - other.width) <= 0.2 * max(self.width, other.width)

    def lined(self, other: Square) -> bool:
        """Eğik sayfada satır boyunca biraz kayar."""
        away = abs(self.left - other.left)
        return abs(self.top - other.top) <= 0.05 * away + self.height / 4

    def touches(self, other: Square) -> bool:
        """Yan yana bitişik kareler seçenek değil, rakam haneleridir."""
        gap = max(self.left, other.left) - min(self.right, other.right)
        return abs(self.top - other.top) < self.height / 2 and gap < self.width


def squares(image: Any) -> list[Square]:
    """Tek başına duran kare harf veya simge olabilir; seçenek en az iki benzer kutudur."""
    import cv2
    import numpy

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12
    )
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, numpy.ones((3, 3), numpy.uint8))
    contours, _ = cv2.findContours(ink, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    nested, _ = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    low, high = SMALLEST * gray.shape[1], LARGEST * gray.shape[1]
    sure: dict[tuple[int, int, int, int], Square] = {}
    likely: dict[tuple[int, int, int, int], Square] = {}
    for contour in (*contours, *nested):
        left, top, width, height = cv2.boundingRect(contour)
        box = (left, top, width, height)
        if not (low <= width <= high and low <= height <= high and 0.8 < width / height < 1.25):
            continue
        if framed(ink, box, SURE):
            sure[box] = filled(ink, box)
        elif framed(ink, box, LIKELY):
            likely[box] = filled(ink, box)
    # Silik kutu, satırında kesin bir kutu veya çoğu boş duran en az üç benzeri varsa kutudur.
    found = [*sure.values()]
    for square in likely.values():
        row = [s for s in likely.values() if square.like(s) and square.lined(s)]
        empty = sum(not s.checked for s in row)
        if any(square.like(s) and square.lined(s) for s in sure.values()) or (
            len(row) >= 3 and empty > len(row) / 2
        ):
            found.append(square)
    kept = [s for s in found if not any(inside(s, other) for other in found)]
    return [
        square
        for square in kept
        if any(square.like(other) for other in kept if other is not square)
        and not any(square.touches(other) for other in kept if other is not square)
    ]


def inside(one: Square, other: Square) -> bool:
    return one is not other and (
        other.left <= one.left
        and other.top <= one.top
        and one.right <= other.right
        and one.bottom <= other.bottom
    )


def framed(ink: Any, box: tuple[int, int, int, int], limits: tuple[float, float, float]) -> bool:
    """Kenarları düz, çevresi boş kare. Harfin kenarı eğri, karekod parçasının çevresi doludur."""
    import numpy

    depth, drawn, dirt = limits
    left, top, width, height = box
    part = ink[top : top + height, left : left + width] > 0
    near = max(round(depth * 20), round(min(width, height) * depth))
    for turn in range(4):
        side = numpy.rot90(part, turn)[:near]
        if side.any(0).mean() < drawn:
            return False
        if not side[:, :near].any():  # e, a ve o harflerinin köşesi boştur
            return False
    space = max(3, round(min(width, height) * 0.2))
    if left < space + 1 or top < space + 1:
        return False
    around = ink[top - space - 1 : top + height + space + 1, left - space - 1 :][
        :, : width + 2 * space + 2
    ]
    return all((numpy.rot90(around, turn)[:space] > 0).mean() <= dirt for turn in range(4))


def filled(ink: Any, box: tuple[int, int, int, int]) -> Square:
    left, top, width, height = box
    margin = max(3, round(min(width, height) * 0.25))
    inner = ink[top + margin : top + height - margin, left + margin : left + width - margin] > 0
    return Square(*box, bool(inner.mean() > FILLED))


def erase(image: Any, found: list[Square]) -> Any:
    """Kutuyu siler; yoksa okuyucu iki yanındaki yazıyı bitiştirir."""
    clean = image.copy()
    for square in found:
        pad = 2
        row = slice(max(square.top - pad, 0), square.bottom + pad)
        around = clean[row, max(square.left - 2 * pad, 0) : square.left]
        paper = around.max(axis=(0, 1)) if around.size else 255
        clean[row, max(square.left - pad, 0) : square.right + pad] = paper
    return clean
