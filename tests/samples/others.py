"""Fatura olmayan sentetik belge: sınıflandırıcının "desteklenmiyor" yolunu sınar.

30 faturalık ölçüm kümesinin parçası değildir.
"""

from __future__ import annotations

import io

from reportlab.pdfgen.canvas import Canvas

from .layouts import Sheet

NAME = "sevk-irsaliyesi.pdf"
LINES = ("SEVK İRSALİYESİ", "İrsaliye No: SYN-IRS-0001", "Koli: 12", "SENTETİK BELGE")


def make_waybill(*more: str) -> tuple[bytes, list[tuple[str, tuple[float, float, float, float]]]]:
    """PDF'i ve sayfadaki satırları konumlarıyla döner."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, invariant=1)
    sheet = Sheet(canvas)
    words = [
        (line, sheet.text(60, 60 + 30 * i, line, 14)) for i, line in enumerate((*LINES, *more))
    ]
    canvas.showPage()
    canvas.save()
    return buffer.getvalue(), words
