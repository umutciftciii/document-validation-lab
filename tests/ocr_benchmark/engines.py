"""Ölçülen yöntemler. Her biri ürünün `OcrAdapter` arayüzünü uygular.

Tesseract ve PaddleOCR yalnızca ölçüm imajında kuruludur (`Dockerfile`).
"""

from __future__ import annotations

import csv
import io
import os
import subprocess
from collections.abc import Callable, Iterator
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pypdfium2
from docflow_contracts.layers import OcrAdapter, SourceFile
from docflow_contracts.types import BBox, DocumentText, Page, Word
from docflow_worker.layers.ocr.local import LocalOcr
from PIL import Image, ImageOps

DPI = 300


def images(file: SourceFile) -> Iterator[Image.Image]:
    """Fotoğraf olduğu gibi, PDF sayfası 300 dpi."""
    if file.mime_type != "application/pdf":
        with Image.open(file.content) as image:
            yield ImageOps.exif_transpose(image).convert("RGB")
        return
    document = pypdfium2.PdfDocument(file.content)
    try:
        for page in document:
            yield page.render(scale=DPI / 72).to_pil().convert("RGB")
            page.close()
    finally:
        document.close()


def ratio(box: tuple[float, ...], size: tuple[float, float]) -> BBox:
    x0, y0, x1, y1 = box
    width, height = size

    def edge(value: float) -> float:
        return round(min(max(value, 0.0), 1.0), 5)

    return edge(x0 / width), edge(y0 / height), edge(x1 / width), edge(y1 / height)


def split(text: str, box: BBox) -> list[Word]:
    """Satırı kelimelere böler; genişlik harf sayısıyla paylaştırılır."""
    step = (box[2] - box[0]) / max(len(text), 1)
    words, position = [], 0
    for part in text.split():
        start = text.index(part, position)
        position = start + len(part)
        left, right = box[0] + start * step, box[0] + position * step
        words.append(Word(text=part, bbox=(round(left, 5), box[1], round(right, 5), box[3])))
    return words


class TextLayer:
    """PDF'in kendi metni. Taranmış belgede ve görüntüde metin yoktur."""

    def __init__(self) -> None:
        self.version = f"pypdfium2-{version('pypdfium2')}"

    def read(self, file: SourceFile) -> DocumentText:
        if file.mime_type != "application/pdf":
            pages = [
                Page(number=n, source="text_layer", words=[]) for n in range(1, file.page_count + 1)
            ]
            return DocumentText(pages=pages)
        document = pypdfium2.PdfDocument(file.content)
        try:
            pages = [
                Page(number=number, source="text_layer", words=self._words(page))
                for number, page in enumerate(document, start=1)
            ]
        finally:
            document.close()
        return DocumentText(pages=pages)

    def _words(self, page: Any) -> list[Word]:
        width, height = page.get_size()
        text = page.get_textpage()
        words = []
        for index in range(text.count_rects()):
            left, bottom, right, top = text.get_rect(index)
            content = text.get_text_bounded(left, bottom, right, top)
            box = ratio((left, height - top, right, height - bottom), (width, height))
            words += split(" ".join(content.split()), box)
        return words


class Tesseract:
    def __init__(self, mode: int) -> None:
        shown = subprocess.run(["tesseract", "--version"], capture_output=True, text=True)  # noqa: S607
        self.version = f"{shown.stdout.split(maxsplit=2)[1]} tur+eng psm {mode}"
        self.mode = mode

    def read(self, file: SourceFile) -> DocumentText:
        pages = []
        for number, image in enumerate(images(file), start=1):
            buffer = io.BytesIO()
            image.save(buffer, "PNG", dpi=(DPI, DPI))
            command = ["tesseract", "-", "-", "-l", "tur+eng", "--psm", str(self.mode), "tsv"]
            done = subprocess.run(command, input=buffer.getvalue(), capture_output=True, check=True)  # noqa: S603
            rows = csv.DictReader(
                io.StringIO(done.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE
            )
            words = []
            for row in rows:
                if row["level"] != "5" or not row["text"].strip():
                    continue
                x, y = int(row["left"]), int(row["top"])
                box = ratio((x, y, x + int(row["width"]), y + int(row["height"])), image.size)
                words.append(Word(text=row["text"].strip(), bbox=box))
            pages.append(Page(number=number, source="ocr", words=words))
        return DocumentText(pages=pages)


class Paddle:
    def __init__(self, **models: str) -> None:
        paddle: Any = import_module("paddleocr")
        self.version = f"paddleocr {version('paddleocr')} " + " + ".join(models.values())
        self.pipeline = paddle.PaddleOCR(
            **models,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            engine="onnxruntime",  # paddlepaddle 3.3.1 bu modelleri oneDNN ile çalıştıramıyor
        )

    def read(self, file: SourceFile) -> DocumentText:
        numpy: Any = import_module("numpy")
        pages = []
        for number, image in enumerate(images(file), start=1):
            [result] = self.pipeline.predict(numpy.asarray(image)[:, :, ::-1])
            words = []
            for text, box in zip(result["rec_texts"], result["rec_boxes"], strict=True):
                words += split(text, ratio(tuple(float(edge) for edge in box), image.size))
            pages.append(Page(number=number, source="ocr", words=words))
        return DocumentText(pages=pages)


def product(dpi: int) -> Callable[[], OcrAdapter]:
    """Ürünün okuyucusu, kendi yalıtılmış süreciyle."""
    return lambda: LocalOcr(Path(os.environ["DOCFLOW_OCR_MODELS"]), dpi)


ENGINES: dict[str, Callable[[], OcrAdapter]] = {
    "urun-200dpi": product(200),
    "urun-300dpi": product(300),
    "metin-katmani": TextLayer,
    # Sayfa bölme kipi sonucu çok değiştirir; seçim ayar setine bakılarak yapılır.
    "tesseract-psm3": lambda: Tesseract(3),
    "tesseract-psm6": lambda: Tesseract(6),
    "tesseract-psm11": lambda: Tesseract(11),
    "paddle-v5-mobil": lambda: Paddle(
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
    ),
    "paddle-v6-kucuk": lambda: Paddle(
        text_detection_model_name="PP-OCRv6_small_det",
        text_recognition_model_name="PP-OCRv6_small_rec",
    ),
    "paddle-v6-orta": lambda: Paddle(
        text_detection_model_name="PP-OCRv6_medium_det",
        text_recognition_model_name="PP-OCRv6_medium_rec",
    ),
}
