"""NuExtract3'e sorulacak soru: sayfa düzenini koruyan metin ve şemadan üretilen JSON şablonu."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from docflow_contracts.types import DocumentSchema, FieldDefinition, ValueType

from docflow_worker.layers.extraction.invoice import NEIGHBOURS, ROW_NEIGHBOURS

# Sayılar da basıldığı gibi istenir; çevirme işini `reading.digits` yapar.
KINDS = {"string": "verbatim-string", "decimal": "verbatim-string", "integer": "verbatim-string"}
KINDS |= {"date": "date", "currency": "currency", "boolean": "boolean"}


def questions(
    items: Sequence[FieldDefinition], neighbours: dict[str, dict[str, ValueType]]
) -> dict[str, str]:
    """Şemanın alanları ve hemen arkalarında, karıştırılan komşu değerler."""
    asked: dict[str, ValueType] = {}
    for item in items:
        asked[item.name] = item.type
        asked |= neighbours.get(item.name, {})
    return {name: KINDS[kind] for name, kind in asked.items()}


def template(schema: DocumentSchema) -> dict[str, Any]:
    known = schema.name == "invoice"
    fields: dict[str, Any] = dict(questions(schema.fields, NEIGHBOURS if known else {}))
    for table in schema.tables:
        fields[table.name] = [questions(table.columns, ROW_NEIGHBOURS if known else {})]
    return fields


def request(document: list[dict[str, Any]], schema: DocumentSchema) -> dict[str, Any]:
    return {
        "messages": [{"role": "user", "content": document}],
        "chat_template_kwargs": {
            "template": json.dumps(template(schema), indent=4),
            "enable_thinking": False,
        },
    }
