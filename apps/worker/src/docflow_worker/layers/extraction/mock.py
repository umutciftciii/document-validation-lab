"""Metni yorumlamaz: sentetik setin cevabını metnin özetinden bulur.

Tanımadığı metinde bütün alanlar boş ve nedenlidir. Sonuç her zaman `MOCK_EXTRACTOR` taşır; gerçek
çıkarımla karıştırılamaz.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from functools import cached_property
from importlib.resources import files
from typing import Any

from docflow_contracts.types import DocumentSchema, DocumentText, Example, Extraction, FieldValue


class MockExtractor:
    version = "mock-1"

    @cached_property
    def _known(self) -> dict[str, Any]:
        text = files(__package__).joinpath("mock_answers.json").read_text(encoding="utf-8")
        known: dict[str, Any] = json.loads(text)
        return known

    def extract(
        self,
        text: DocumentText,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        examples: Sequence[Example] = (),
    ) -> Extraction:
        known = self._known.get(text.digest)
        if known is None or known["schema"] != [schema.name, schema.version]:
            missing = FieldValue.missing("extraction_failed")
            return Extraction(
                fields={field.name: missing for field in schema.fields},
                tables={table.name: [] for table in schema.tables},
                reasons=["MOCK_EXTRACTOR"],
            )
        return Extraction.model_validate(
            {"fields": known["fields"], "tables": known["tables"], "reasons": ["MOCK_EXTRACTOR"]}
        )
