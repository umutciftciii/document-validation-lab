"""Dosyayı okumaz: sentetik setin metnini dosya özetinden bulur, tanımadığı dosyada boş döner."""

from __future__ import annotations

import json
from functools import cached_property
from importlib.resources import files
from typing import Any

from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentText, Page


class MockOcr:
    version = "mock-1"

    @cached_property
    def _known(self) -> dict[str, Any]:
        text = files(__package__).joinpath("mock_pages.json").read_text(encoding="utf-8")
        known: dict[str, Any] = json.loads(text)
        return known

    def read(self, file: SourceFile) -> DocumentText:
        known = self._known.get(file.sha256.hex())
        if known is not None:
            return DocumentText.model_validate(known)
        pages = [
            Page(number=number, source="ocr", words=[]) for number in range(1, file.page_count + 1)
        ]
        return DocumentText(pages=pages)
