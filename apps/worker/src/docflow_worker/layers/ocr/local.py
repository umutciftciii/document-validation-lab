"""Belgeyi yerelde okur: sayfanın metin katmanı varsa onu, yoksa görüntüsünü PP-OCRv5 ile.

Karekodlar her sayfanın görüntüsünden ayrıca okunur; okunamaması belgeyi durdurmaz.

Hangi sayfanın nasıl okunduğu sonuçta yazar. Dosya bu süreçte açılmaz (`read_file.py`,
`read_codes.py`).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryFile

from docflow_contracts.layers import SourceFile
from docflow_contracts.types import Code, DocumentText, Page, Word
from pydantic import TypeAdapter

from docflow_worker.errors import DocumentError
from docflow_worker.isolation import run_isolated
from docflow_worker.layers.ocr.read_file import DETECTOR, RECOGNIZER

READ = (sys.executable, "-I", "-m", "docflow_worker.layers.ocr.read_file")
TEXT_LAYER_SECONDS = 30
OCR_SECONDS = 120
PAGES = TypeAdapter(list[list[Word] | None])
READ_CODES = (sys.executable, "-I", "-m", "docflow_worker.layers.ocr.read_codes")
CODE_SECONDS = 45
CODES = TypeAdapter(list[list[Code]])

log = logging.getLogger(__name__)


class LocalOcr:
    def __init__(self, models: Path, dpi: int) -> None:
        for name in (f"{DETECTOR}.onnx", f"{RECOGNIZER}.onnx"):
            if not (models / name).is_file():
                raise FileNotFoundError(models / name)
        self.models, self.dpi = models, dpi
        self.version = (
            f"pypdfium2-{version('pypdfium2')}+ppocrv5-mobile-latin-{dpi}dpi"
            f"+zxing-{version('zxing-cpp')}+boxes-1"
        )

    def read(self, file: SourceFile) -> DocumentText:
        found: list[list[Word] | None] = [None] * file.page_count
        if file.mime_type == "application/pdf":
            found = self._run(file, (), TEXT_LAYER_SECONDS, file.page_count)
        images = [number for number, words in enumerate(found, start=1) if words is None]
        read: dict[int, list[Word] | None] = {}
        if images:
            arguments = (str(self.models), str(self.dpi), ",".join(map(str, images)))
            pages = self._run(file, arguments, OCR_SECONDS, len(images))
            read = dict(zip(images, pages, strict=True))
        codes = self._codes(file)
        return DocumentText(
            pages=[
                Page(number=number, source="text_layer", words=words, codes=codes[number - 1])
                if words is not None
                else Page(
                    number=number, source="ocr", words=read[number] or [], codes=codes[number - 1]
                )
                for number, words in enumerate(found, start=1)
            ]
        )

    def _codes(self, file: SourceFile) -> list[list[Code]]:
        """Karekod yalnızca karşılaştırma içindir: okunamazsa kural bakılmamış kalır."""
        with TemporaryFile() as output:
            try:
                run_isolated(READ_CODES, file.content, output, CODE_SECONDS)
                pages = CODES.validate_json(output.read())
            except (DocumentError, ValueError) as error:
                log.warning("karekod okunamadı: %s", type(error).__name__)
                pages = []
        return pages if len(pages) == file.page_count else [[] for _ in range(file.page_count)]

    def _run(
        self, file: SourceFile, arguments: Sequence[str], seconds: float, count: int
    ) -> list[list[Word] | None]:
        with TemporaryFile() as output:
            run_isolated((*READ, *arguments), file.content, output, seconds)
            try:
                pages = PAGES.validate_json(output.read())
            except ValueError as error:
                raise DocumentError("DOCUMENT_REJECTED") from error
        if len(pages) != count:
            raise DocumentError("DOCUMENT_REJECTED")
        return pages
