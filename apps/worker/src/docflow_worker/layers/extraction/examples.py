"""Belge tanıtma: aynı tasarımda onaylanmış bir belge, sorunun içinde modele gösterilir.

Modelin gördüğü örnek değer sonuca geçemez: yanıt her zamanki gibi yeni belgede aranır.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from docflow_contracts.types import DocumentSchema, Example, FieldValue, ValueType

from docflow_worker.layers.extraction.nuextract import KINDS
from docflow_worker.layers.extraction.reading import digits

# Aynı tasarımın belgelerinde ortak etiketler, ayrı tasarımlardan çok daha fazladır.
MIN_SIMILARITY = 0.35
WORD = re.compile(r"[^\W\d_]{2,}")
# Modelin soru işaretleri. Belgede geçerse soruyu bölemesin.
MARKS = re.compile(r"<\|[^|<>]*\|>|[【】]")


def words(layout: str) -> frozenset[str]:
    return frozenset(WORD.findall(layout.casefold()))


def similarity(one: str, other: str) -> float:
    first, second = words(one), words(other)
    return len(first & second) / len(first | second) if first and second else 0.0


def nearest(layout: str, examples: Sequence[Example]) -> Example | None:
    """Hiçbiri yeterince benzemiyorsa None: tanınmayan tasarım örneksiz okunur."""
    scored = [(similarity(layout, example.layout), example) for example in examples]
    score, example = max(scored, key=lambda item: item[0], default=(0.0, None))
    return example if score >= MIN_SIMILARITY else None


def plain_template(schema: DocumentSchema) -> dict[str, Any]:
    fields: dict[str, Any] = {field.name: KINDS[field.type] for field in schema.fields}
    for table in schema.tables:
        fields[table.name] = [{column.name: KINDS[column.type] for column in table.columns}]
    return fields


def printed(cell: FieldValue | None, kind: ValueType, layout: str) -> object:
    """Değerin belgede basılı hâli; model sayıyı da basıldığı gibi yazar."""
    if cell is None or cell.value is None:
        return None
    if kind in ("date", "currency", "boolean"):
        return cell.value
    if cell.raw_value is not None:
        return cell.raw_value
    value = str(cell.value)
    if kind == "decimal":  # kişinin yazdığı değerin belgedeki yazılışı aranır
        for token in layout.split():
            read = digits(token)
            if read is not None and same_number(f"{'-' if read[1] else ''}{read[0].plain}", value):
                return token
    return value


def same_number(one: str, other: str) -> bool:
    try:
        return Decimal(one) == Decimal(other)
    except InvalidOperation:
        return False


def answer(example: Example, schema: DocumentSchema) -> dict[str, Any]:
    out: dict[str, Any] = {
        field.name: printed(example.fields.get(field.name), field.type, example.layout)
        for field in schema.fields
    }
    for table in schema.tables:
        out[table.name] = [
            {c.name: printed(row.get(c.name), c.type, example.layout) for c in table.columns}
            for row in example.tables.get(table.name, [])
        ]
    return out


def clean(text: str) -> str:
    return MARKS.sub(" ", text).strip("\n")


def question(layout: str, example: Example, schema: DocumentSchema) -> str:
    """NuExtract3'ün sohbet şablonunun örnekli hâli; `/completion` düz metin ister."""
    asked = json.dumps(plain_template(schema), indent=4)
    shown = clean(json.dumps(answer(example, schema), ensure_ascii=False, indent=4))
    return (
        "<|im_start|>user\n【task】structured\n"
        f"【template_start】{asked}【template_end】\n"
        "【examples_start】\n"
        f"【example_input_start】{clean(example.layout)}【example_input_end】\n"
        f"【example_output_start】{shown}【example_output_end】\n"
        "【examples_end】\n"
        f"【document_start】\n{clean(layout)}\n【document_end】<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
