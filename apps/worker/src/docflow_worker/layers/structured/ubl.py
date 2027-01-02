"""e-Fatura XML'ini (UBL-TR) okur. Dosya bu süreçte ayrıştırılmaz (`read_ubl.py`)."""

from __future__ import annotations

import json
import sys
from tempfile import TemporaryFile
from typing import BinaryIO

from docflow_contracts.layers import StructuredReading
from docflow_contracts.types import DocumentSchema, Extraction, FieldDefinition, FieldValue

from docflow_worker.isolation import run_isolated

READ = (sys.executable, "-I", "-m", "docflow_worker.layers.structured.read_ubl")
SECONDS = 30
# Okunan alanların anlamı bu türlerle sabittir. Şemada aynı ad başka türdeyse değer verilmez.
TYPES = {
    "supplier_name": "string",
    "supplier_tax_id": "string",
    "invoice_number": "string",
    "issue_date": "date",
    "currency": "currency",
    "subtotal": "decimal",
    "tax_total": "decimal",
    "total": "decimal",
    "withholding_total": "decimal",
    "payable_total": "decimal",
    "description": "string",
    "quantity": "decimal",
    "unit_price": "decimal",
    "line_total": "decimal",
}


class UblReader:
    version = "ubl-tr-1"
    types = frozenset({"invoice"})

    def read(self, file: BinaryIO, schema: DocumentSchema) -> StructuredReading:
        with TemporaryFile() as output:
            run_isolated(READ, file, output, SECONDS)
            answer = json.loads(output.read())
        found = Extraction.model_validate({key: answer[key] for key in ("fields", "tables")})
        return StructuredReading(answer["document_type"], fit(found, schema))


def fit(found: Extraction, schema: DocumentSchema) -> Extraction:
    """Yalnızca şemanın istediği alanlar kalır; karşılığı okunmayan alan açıkça eksiktir."""

    def row(values: dict[str, FieldValue], columns: list[FieldDefinition]) -> dict[str, FieldValue]:
        unread = FieldValue.missing("extraction_failed")
        return {
            column.name: values.get(column.name, unread)
            if TYPES.get(column.name) == column.type
            else unread
            for column in columns
        }

    return Extraction(
        fields=row(found.fields, schema.fields),
        tables={
            table.name: [row(values, table.columns) for values in found.tables.get(table.name, [])]
            for table in schema.tables
        },
    )
