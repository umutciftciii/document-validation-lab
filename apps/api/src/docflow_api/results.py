"""Belgenin sonucu ve sayfa görüntüleri: `/v1/documents/{document_id}/...`."""

import re
from datetime import datetime
from io import BytesIO
from typing import Annotated, Any, Literal
from uuid import UUID

from docflow_contracts.types import DocumentSchema, Evidence, MissingReason, ReasonCode, ValueType
from docflow_core.storage import ObjectStore, StorageUnavailable, page_key
from fastapi import APIRouter, Depends, Request, Response
from psycopg.rows import class_row, dict_row
from pydantic import BaseModel, Field

from docflow_api.access import EVERYONE, Access, Connection, Principal
from docflow_api.documents import Reader, require_document
from docflow_api.errors import ApiError, not_found, unavailable

router = APIRouter(prefix="/v1/documents/{document_id}")
ResultReader = Annotated[Principal, Depends(Access("results:read", EVERYONE))]
CELL = re.compile(r"(?P<table>[a-z0-9_]+)\[(?P<row>[0-9]+)\]\.(?P<column>[a-z0-9_]+)")


class Validation(BaseModel):
    passed: bool
    codes: list[ReasonCode]


class ExtractedField(BaseModel):
    value: str | int | bool | None
    value_type: ValueType
    raw_value: str | None
    missing_reason: MissingReason | None
    confidence: float | None
    evidence: Evidence | None
    validation: Validation


class Column(BaseModel):
    name: str
    value_type: ValueType


class SchemaReference(BaseModel):
    name: str
    version: int
    columns: dict[str, list[Column]]


class Versions(BaseModel):
    ocr: str | None
    classifier: str
    extractor: str
    validator: str


class ExtractionResult(BaseModel):
    document_id: UUID
    job_id: UUID
    status: Literal["needs_review", "approved", "rejected"]
    verified: bool
    revision: int
    document_type: str
    schema_reference: SchemaReference = Field(serialization_alias="schema")
    fields: dict[str, ExtractedField]
    tables: dict[str, list[dict[str, ExtractedField]]]
    reasons: list[ReasonCode]
    versions: Versions
    created_at: datetime
    verified_at: datetime | None
    decision_reason: str | None


class Latest(BaseModel):
    """Son revizyon, alanları dışında."""

    id: UUID
    document_id: UUID
    job_id: UUID
    schema_version_id: UUID
    status: Literal["needs_review", "approved", "rejected"]
    revision: int
    reasons: list[ReasonCode]
    raw_output: dict[str, Any] | None
    created_at: datetime
    verified_at: datetime | None
    decision_reason: str | None
    document_type: str
    versions: Versions
    definition: DocumentSchema

    @property
    def supported(self) -> bool:
        """Şema bu türe ait değilse hiçbir alan aranmamıştır."""
        return self.document_type == self.definition.document_type


LATEST = """
SELECT e.id, e.document_id, e.job_id, e.schema_version_id, e.status, e.revision, e.reasons,
  e.raw_output, e.created_at, e.verified_at, e.decision_reason, d.document_type, j.versions,
  s.definition
FROM extraction e
JOIN document d ON d.id = e.document_id
JOIN processing_job j ON j.id = e.job_id
JOIN document_schema s ON s.id = e.schema_version_id
WHERE e.document_id = %s
ORDER BY e.revision DESC LIMIT 1
"""


def latest_revision(connection: Connection, document_id: UUID) -> Latest:
    row = connection.cursor(row_factory=class_row(Latest)).execute(LATEST, [document_id]).fetchone()
    if row is None:
        raise RuntimeError("incelenen belgenin sonucu yok")
    return row


def as_result(connection: Connection, last: Latest) -> ExtractionResult:
    schema = last.definition
    cells = read_fields(connection, last.id)
    fields, tables = arrange(cells, schema) if last.supported else ({}, {})
    columns = {
        table.name: [Column(name=c.name, value_type=c.type) for c in table.columns]
        for table in schema.tables
        if table.name in tables
    }
    return ExtractionResult(
        document_id=last.document_id,
        job_id=last.job_id,
        status=last.status,
        verified=last.status == "approved",
        revision=last.revision,
        document_type=last.document_type,
        schema_reference=SchemaReference(name=schema.name, version=schema.version, columns=columns),
        fields=fields,
        tables=tables,
        reasons=last.reasons,
        versions=last.versions,
        created_at=last.created_at,
        verified_at=last.verified_at,
        decision_reason=last.decision_reason,
    )


def read_fields(connection: Connection, extraction_id: UUID) -> dict[str, ExtractedField]:
    rows = connection.cursor(row_factory=dict_row).execute(
        "SELECT path, value, value_type, raw_value, missing_reason, confidence, evidence_source,"
        " page, bbox, excerpt, validation FROM extracted_field WHERE extraction_id = %s",
        [extraction_id],
    )
    return {row["path"]: read_field(row) for row in rows}


def read_field(row: dict[str, Any]) -> ExtractedField:
    evidence = None
    if row["evidence_source"] is not None:
        evidence = {key: row[key] for key in ("page", "bbox", "excerpt")}
        evidence["source"] = row["evidence_source"]
    return ExtractedField.model_validate(row | {"evidence": evidence})


def arrange(
    cells: dict[str, ExtractedField], schema: DocumentSchema
) -> tuple[dict[str, ExtractedField], dict[str, list[dict[str, ExtractedField]]]]:
    """Satırları şemadaki sıraya dizer. Satırı olmayan tablo boş liste olarak görünür."""
    fields = {f.name: cells[f.name] for f in schema.fields if f.name in cells}
    found: dict[str, dict[int, dict[str, ExtractedField]]] = {}
    for path, cell in cells.items():
        if match := CELL.fullmatch(path):
            rows = found.setdefault(match["table"], {})
            rows.setdefault(int(match["row"]), {})[match["column"]] = cell
    tables = {}
    for table in schema.tables:
        rows = found.get(table.name, {})
        tables[table.name] = [
            {c.name: rows[index][c.name] for c in table.columns if c.name in rows[index]}
            for index in sorted(rows)
        ]
    return fields, tables


@router.get("/result")
def get_document_result(document_id: UUID, principal: ResultReader) -> ExtractionResult:
    with principal.transaction() as connection:
        document = require_document(connection, document_id)
        if document.status in {"queued", "processing", "failed"}:
            raise ApiError(409, "RESULT_NOT_READY", "Belgenin sonucu yok; durumuna bakın.")
        return as_result(connection, latest_revision(connection, document_id))


@router.get("/pages/{page}", response_class=Response)
def get_document_page(
    document_id: UUID, page: int, principal: Reader, request: Request
) -> Response:
    """Görüntüyü worker üretir; API belgeyi açmaz ve depo adresi vermez."""
    with principal.transaction() as connection:
        document = require_document(connection, document_id)
    if document.page_count is None:
        raise ApiError(409, "RESULT_NOT_READY", "Sayfa görüntüleri yok; belgenin durumuna bakın.")
    if not 1 <= page <= document.page_count:
        raise not_found()
    objects: ObjectStore = request.app.state.object_store
    content = BytesIO()
    try:
        objects.download(page_key(principal.tenant_id, document_id, page), content)
    except StorageUnavailable as error:
        raise unavailable() from error
    return Response(
        content.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
