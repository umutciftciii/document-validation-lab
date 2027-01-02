"""Sonucun değişmez revizyonu: worker ilk sonucu, API kişinin düzeltmesini aynı yoldan yazar."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from docflow_contracts.types import ValidatedExtraction, ValidatedField
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Revision:
    """`codes`: karekod içerikleri. Düzeltmeden sonra kurallar yeniden çalışsın diye saklanır.

    `layout`: belgenin düz metni; belge örnek yapılırsa kullanılır. Yalnızca worker yazar.
    """

    tenant_id: UUID
    document_id: UUID
    job_id: UUID
    schema_version_id: UUID
    number: int
    codes: list[str]
    created_by: UUID | None = None
    layout: str | None = None


def write_revision(
    connection: psycopg.Connection[Any], revision: Revision, result: ValidatedExtraction
) -> UUID:
    row = connection.execute(
        "INSERT INTO extraction (tenant_id, document_id, job_id, schema_version_id, revision,"
        " status, reasons, raw_output, created_by)"
        " VALUES (%s, %s, %s, %s, %s, 'needs_review', %s, %s, %s) RETURNING id",
        [
            revision.tenant_id,
            revision.document_id,
            revision.job_id,
            revision.schema_version_id,
            revision.number,
            list(result.reasons),
            Jsonb(
                {"unchecked_rules": result.unchecked_rules, "codes": revision.codes}
                | ({} if revision.layout is None else {"layout": revision.layout})
            ),
            revision.created_by,
        ],
    ).fetchone()
    if row is None:
        raise RuntimeError("sonuç yazılamadı")
    fields = dict(result.fields)
    for table, rows in result.tables.items():
        for index, cells in enumerate(rows):
            fields |= {f"{table}[{index}].{name}": cell for name, cell in cells.items()}
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO extracted_field (tenant_id, extraction_id, path, value_type, value,"
            " raw_value, missing_reason, confidence, evidence_source, page, bbox, excerpt,"
            " validation) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [_field_row(revision.tenant_id, row[0], path, cell) for path, cell in fields.items()],
        )
    identifier: UUID = row[0]
    return identifier


def _field_row(tenant_id: UUID, extraction_id: UUID, path: str, cell: ValidatedField) -> list[Any]:
    field, evidence = cell.field, cell.field.evidence
    return [
        tenant_id,
        extraction_id,
        path,
        cell.value_type,
        None if field.value is None else Jsonb(field.value),
        field.raw_value,
        field.missing_reason,
        field.confidence,
        evidence and evidence.source,
        evidence and evidence.page,
        list(evidence.bbox) if evidence and evidence.bbox else None,
        evidence and evidence.excerpt,
        Jsonb({"passed": not cell.codes, "codes": cell.codes}),
    ]
