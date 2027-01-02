"""Yerel çıkarıcı: soruyu iç ağdaki model servisine sorar, yanıtı belgeye bağlar.

Servis düz metin alır ve metin verir; yanıtı güvenilmeyen veridir. İçindeki hiçbir değer belgede
bulunmadan sonuca girmez.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from docflow_contracts.layers import ExtractionInvalid
from docflow_contracts.types import DocumentSchema, DocumentText, Example, Extraction

from docflow_worker.layers.extraction.examples import nearest, question
from docflow_worker.layers.extraction.grounding import ground
from docflow_worker.layers.extraction.hybrid import assemble, layout_text, prompt_text
from docflow_worker.layers.extraction.invoice import completed
from docflow_worker.layers.extraction.nuextract import template
from docflow_worker.layers.extraction.places import settled
from docflow_worker.layers.extraction.reading import Reading
from docflow_worker.layers.extraction.split_rows import merged
from docflow_worker.model_service import SECONDS, AnswerInvalid, ModelService

ANSWER_TOKENS = 4000


class LocalExtractor:
    version = "nuextract3-q4-hybrid-12"

    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._model = ModelService(url, seconds)

    def extract(
        self,
        text: DocumentText,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        examples: Sequence[Example] = (),
    ) -> Extraction:
        if text.is_empty:
            return assemble({}, text, schema, own_ids)
        taught = self._taught(text, schema, examples)
        if taught is None:
            return self._untaught(text, schema, own_ids)
        rest = without(schema, taught)
        if not rest.fields and not rest.tables:
            return taught
        # Örnek onaylandıktan sonra eklenen alanlar: örnek onları boş gösterirdi.
        found = self._untaught(text, rest, own_ids)
        return found.model_copy(
            update={
                "fields": taught.fields | found.fields,
                "tables": taught.tables | found.tables,
                "reasons": [*taught.reasons, *found.reasons],
            }
        )

    def _untaught(
        self, text: DocumentText, schema: DocumentSchema, own_ids: Collection[str]
    ) -> Extraction:
        asked = completed(schema)
        try:
            answer = self._model.ask(prompt_text(text, asked), template(asked), ANSWER_TOKENS)
        except AnswerInvalid as error:
            raise ExtractionInvalid(str(error)) from error
        return only(schema, assemble(answer, text, asked, own_ids))

    def _taught(
        self, text: DocumentText, schema: DocumentSchema, examples: Sequence[Example]
    ) -> Extraction | None:
        """Örneğin bildiği alanlar. Örnek yoksa veya soru sınırı aşıyorsa None."""
        layout = layout_text(Reading(text))
        example = nearest(layout, examples)
        if example is None:
            return None
        known = covered(schema, example)
        if not known.fields and not known.tables:
            return None
        try:
            answer = self._model.complete(question(layout, example, known), ANSWER_TOKENS)
        except AnswerInvalid:
            return None
        # Kalem ve taraf kuralları tasarımı bilmeyen okuma içindir; örnekle okunanı bozar.
        answer = settled(answer, layout, example, known)
        found = ground(answer, Reading(text), known)
        for table in known.tables:
            shown = example.tables[table.name]
            found.tables[table.name] = merged(found.tables[table.name], shown, table)
        return found.extraction()


def covered(schema: DocumentSchema, example: Example) -> DocumentSchema:
    return schema.model_copy(
        update={
            "fields": [field for field in schema.fields if field.name in example.fields],
            "tables": [table for table in schema.tables if table.name in example.tables],
        }
    )


def without(schema: DocumentSchema, found: Extraction) -> DocumentSchema:
    return schema.model_copy(
        update={
            "fields": [field for field in schema.fields if field.name not in found.fields],
            "tables": [table for table in schema.tables if table.name not in found.tables],
        }
    )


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
