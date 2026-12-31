"""NuExtract3'e sorulacak soru: sayfa düzenini koruyan metin ve şemadan üretilen JSON şablonu."""

from __future__ import annotations

import json
from typing import Any

from docflow_contracts.types import DocumentSchema

from docflow_worker.layers.extraction.invoice import NEIGHBOURS

# Sayılar da basıldığı gibi istenir; çevirme işini `reading.digits` yapar.
KINDS = {"string": "verbatim-string", "decimal": "verbatim-string", "integer": "verbatim-string"}
KINDS |= {"date": "date", "currency": "currency", "boolean": "boolean"}


def questions(schema: DocumentSchema) -> dict[str, str]:
    """Şemanın alanları ve hemen arkalarında, karıştırılan komşu değerler."""
    asked: dict[str, str] = {}
    neighbours = NEIGHBOURS if schema.name == "invoice" else {}
    for item in schema.fields:
        asked[item.name] = item.type
        asked |= neighbours.get(item.name, {})
    return asked


def request(document: list[dict[str, Any]], schema: DocumentSchema) -> dict[str, Any]:
    fields: dict[str, Any] = {name: KINDS[kind] for name, kind in questions(schema).items()}
    tables = {t.name: [{c.name: KINDS[c.type] for c in t.columns}] for t in schema.tables}
    return {
        "messages": [{"role": "user", "content": document}],
        "chat_template_kwargs": {
            "template": json.dumps(fields | tables, indent=4),
            "enable_thinking": False,
        },
    }
