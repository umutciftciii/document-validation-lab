"""Yalıtılmış süreçte çalışır: dosyanın sayfalarındaki karekodları okur.

Girdi stdin'den gelir; stdout'a önce tek satır JSON, sonra sayfa başına karekod listesi yazılır.
Karekodun içeriği belge metni gibi güvenilmeyen veridir: içindeki adres açılmaz. Çağıran `local.py`.
"""

from __future__ import annotations

import io
import json
import sys
from typing import Any

from docflow_worker.errors import DocumentError
from docflow_worker.inspect_file import limit_resources, pdf_errors
from docflow_worker.layers.ocr.read_file import (
    OCR_MEMORY_BYTES,
    Box,
    one_blas_thread,
    pdf_image,
    photo,
    shrink,
)
from docflow_worker.sandbox import seal

DPI = 300  # küçük basılmış karekod için okumadan yüksek
CPU_SECONDS = 30
MAX_CODES = 20  # sayfa başına; fazlası okunmaz
MAX_TEXT = 4096  # contracts `Code.text` sınırı

type Code = dict[str, object]


def codes(image: Any) -> list[Code]:
    import zxingcpp

    height, width = image.shape[:2]
    found: list[Code] = []
    for code in zxingcpp.read_barcodes(
        image,
        formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode),
        text_mode=zxingcpp.TextMode.Plain,
    ):
        if not code.text or len(code.text) > MAX_TEXT:
            continue
        place = code.position
        corners = (place.top_left, place.top_right, place.bottom_right, place.bottom_left)
        across = [min(max(corner.x / width, 0), 1) for corner in corners]
        down = [min(max(corner.y / height, 0), 1) for corner in corners]
        box: Box = (min(across), min(down), max(across), max(down))
        found.append({"text": code.text, "bbox": [round(edge, 5) for edge in box]})
    return found[:MAX_CODES]


def read(content: bytes) -> list[list[Code]]:
    if not content.startswith(b"%PDF-"):
        return [codes(shrink(photo(content), DPI))]
    import pypdfium2

    with pdf_errors():
        document = pypdfium2.PdfDocument(content)
        document.init_forms()
        return [codes(pdf_image(page, DPI)) for page in document]


def main() -> None:
    one_blas_thread()
    import cv2
    import pypdfium2.raw  # noqa: F401  kitaplıklar kapanmadan yüklenir
    import zxingcpp  # noqa: F401

    limit_resources(OCR_MEMORY_BYTES, CPU_SECONDS)
    cv2.setNumThreads(1)  # yeni iş parçacığı yasak
    seal()
    result: dict[str, object] = {}
    pages: object = None
    try:
        pages = read(sys.stdin.buffer.read())
    except DocumentError as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "DOCUMENT_REJECTED"}
    output = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    output.write(json.dumps(result) + "\n")
    output.write(json.dumps(pages, ensure_ascii=False))
    output.flush()


if __name__ == "__main__":
    main()
