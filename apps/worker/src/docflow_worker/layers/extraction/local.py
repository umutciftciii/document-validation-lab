"""Yerel çıkarıcı: soruyu iç ağdaki model servisine sorar, yanıtı belgeye bağlar.

Servis düz metin alır ve metin verir; yanıtı güvenilmeyen veridir. İçindeki hiçbir değer belgede
bulunmadan sonuca girmez.
"""

from __future__ import annotations

from collections.abc import Collection

from docflow_contracts.layers import ExtractionInvalid
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction

from docflow_worker.layers.extraction.hybrid import assemble, prompt_text
from docflow_worker.layers.extraction.invoice import completed
from docflow_worker.layers.extraction.nuextract import template
from docflow_worker.model_service import SECONDS, AnswerInvalid, ModelService

ANSWER_TOKENS = 4000


class LocalExtractor:
    version = "nuextract3-q4-hybrid-5"

    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._model = ModelService(url, seconds)

    def extract(
        self, text: DocumentText, schema: DocumentSchema, own_ids: Collection[str] = ()
    ) -> Extraction:
        if text.is_empty:
            return assemble({}, text, schema, own_ids)
        asked = completed(schema)
        try:
            answer = self._model.ask(prompt_text(text, asked), template(asked), ANSWER_TOKENS)
        except AnswerInvalid as error:
            raise ExtractionInvalid(str(error)) from error
        return only(schema, assemble(answer, text, asked, own_ids))


def only(schema: DocumentSchema, found: Extraction) -> Extraction:
    """Şemanın istemediği alan sonuca girmez."""
    return found.model_copy(
        update={
            "fields": {field.name: found.fields[field.name] for field in schema.fields},
            "tables": {
                table.name: [
                    {column.name: row[column.name] for column in table.columns}
                    for row in found.tables[table.name]
                ]
                for table in schema.tables
            },
        }
    )
