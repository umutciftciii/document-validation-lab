"""İşaret kutuları: hangisinin işaretli olduğu okunur, harf ve rakam kutu sayılmaz."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import cv2
import numpy
import pytest
from docflow_worker.layers.ocr.boxes import erase, squares
from reportlab.pdfgen.canvas import Canvas

from .test_ocr import drawn, text_layer

OPTIONS = (100, 350, 600, 850)
SIDE = 24


def sheet(checked: int | None = None, lefts: Sequence[int] = OPTIONS) -> Any:
    image = numpy.full((700, 1656, 3), 250, numpy.uint8)
    for index, left in enumerate(lefts):
        cv2.rectangle(image, (left, 300), (left + SIDE, 300 + SIDE), (40, 40, 40), 2)
        if index == checked:
            for start, end in ((6, 18), (18, 6)):
                cv2.line(image, (left + start, 306), (left + end, 318), (40, 40, 40), 2)
        cv2.putText(image, "Secenek", (left + 45, 321), 0, 0.8, (20, 20, 20), 2)
    return image


@pytest.mark.parametrize("checked", [None, 0, 2, 3])
@pytest.mark.parametrize("angle", [0.0, 0.8, -0.8])
def test_checked_box_is_found_on_a_tilted_page(checked: int | None, angle: float) -> None:
    image = sheet(checked)
    turn = cv2.getRotationMatrix2D((828, 350), angle, 1)
    image = cv2.warpAffine(image, turn, (1656, 700), borderValue=(250, 250, 250))
    found = sorted(squares(image), key=lambda square: square.left)
    assert [square.checked for square in found] == [index == checked for index in range(4)]


def test_letters_and_lonely_squares_are_not_boxes() -> None:
    image = numpy.full((700, 1656, 3), 250, numpy.uint8)
    for row, text in enumerate(("O D B 0 8 9 6 Q", "e a o c O D", "KDV ORANI %20,00")):
        cv2.putText(image, text, (100, 200 + 100 * row), 0, 0.9, (20, 20, 20), 2)
    assert squares(image) == []
    assert squares(sheet(lefts=(100,))) == []


def test_digit_cells_are_not_options() -> None:
    """Kimlik numarası için yan yana çizilmiş haneler."""
    assert squares(sheet(lefts=[100 + 34 * index for index in range(11)])) == []


def test_erased_box_leaves_the_text() -> None:
    image = sheet(1)
    clean = erase(image, squares(image))
    assert squares(clean) == []
    assert (clean[:, 145:330] == image[:, 145:330]).all()


def test_printed_cross_becomes_a_checked_box() -> None:
    def draw(canvas: Canvas) -> None:
        canvas.setFont("Helvetica", 5)
        for index, name in enumerate(("Evet", "Hayir", "Belki")):
            left = 20 + 90 * index
            canvas.rect(left, 250, 5, 5)
            if index == 1:
                canvas.drawCentredString(left + 2.5, 250.8, "X")
            canvas.drawString(left + 9, 250.8, name)

    (words,) = text_layer(drawn(draw))
    ordered = [word["text"] for word in sorted(words, key=lambda word: word["bbox"][0])]
    assert ordered == ["☐", "Evet", "☒", "Hayir", "☐", "Belki"]
