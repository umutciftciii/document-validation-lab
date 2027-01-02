"""Belge tanıtma: `/v1/schemas/{schema_version_id}/examples`.

Örnek, kişinin onayladığı bir belgedir. Aynı tasarımdaki sonraki belgeler okunurken modele
gösterilir. Örnek durdukça belgenin saklama süresi dolmaz; belge elle silinince örnek de silinir.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from docflow_api.access import Connection
from docflow_api.documents import lock_document
from docflow_api.errors import ApiError, not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql
from docflow_api.results import ExtractedField, Latest, arrange, latest_revision, read_fields
from docflow_api.schemas import Manager, Reader

router = APIRouter(prefix="/v1/schemas/{schema_version_id}/examples")
MAX_EXAMPLES = 200
MAX_LAYOUT = 12_000
SELECT = """
SELECT * FROM (
  SELECT e.id, e.schema_version_id, e.document_id, d.filename, e.created_at
  FROM schema_example e JOIN document d ON d.id = e.document_id
  WHERE d.deleted_at IS NULL AND d.expires_at > now()
) example"""


# Örnek türündür: sürüm değişince yeni sürümün altında da görünür ve kullanılır.
VERSIONS = """
SELECT s.id FROM document_schema s JOIN document_schema c ON c.name = s.name
WHERE c.id = %(schema)s"""


class SchemaExample(Item):
    schema_version_id: UUID
    document_id: UUID
    filename: str


class SchemaExampleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID


def require_schema(connection: Connection, schema_version_id: UUID) -> None:
    known = connection.execute("SELECT FROM document_schema WHERE id = %s", [schema_version_id])
    if known.fetchone() is None:
        raise not_found()


@router.get("")
def list_schema_examples(
    schema_version_id: UUID, principal: Reader, request: Annotated[PageRequest, Depends()]
) -> Page[SchemaExample]:
    with principal.transaction() as connection:
        require_schema(connection, schema_version_id)
        rows = (
            connection.cursor(row_factory=class_row(SchemaExample))
            .execute(
                SELECT + page_sql(f"schema_version_id IN ({VERSIONS})"),
                request.parameters | {"schema": schema_version_id},
            )
            .fetchall()
        )
    return request.page(rows)


@router.post("", status_code=201)
def create_schema_example(
    schema_version_id: UUID, body: SchemaExampleCreate, principal: Manager
) -> SchemaExample:
    try:
        with principal.transaction() as connection:
            require_schema(connection, schema_version_id)
            if lock_document(connection, body.document_id) != "approved":
                raise ApiError(409, "INVALID_STATE", "Yalnızca onaylanmış belge örnek olabilir.")
            last = latest_revision(connection, body.document_id)
            if last.schema_version_id != schema_version_id or not last.supported:
                raise ApiError(409, "INVALID_STATE", "Belge bu şemayla okunmamış.")
            principal.limit(connection, "schema_example", MAX_EXAMPLES)
            row = connection.execute(
                "INSERT INTO schema_example"
                " (tenant_id, schema_version_id, document_id, layout, answer, document_expires_at)"
                " SELECT %s, %s, id, %s, %s, expires_at FROM document WHERE id = %s RETURNING id",
                [
                    principal.tenant_id,
                    schema_version_id,
                    layout(connection, last),
                    Jsonb(answer(connection, last)),
                    body.document_id,
                ],
            ).fetchone()
            assert row is not None  # noqa: S101
            connection.execute(
                "UPDATE document SET expires_at = 'infinity' WHERE id = %s", [body.document_id]
            )
            metadata = {"document_id": str(body.document_id)}
            principal.audit(
                connection, "schema.example_added", "schema", schema_version_id, metadata
            )
            created = (
                connection.cursor(row_factory=class_row(SchemaExample))
                .execute(f"{SELECT} WHERE id = %s", [row[0]])
                .fetchone()
            )
            assert created is not None  # noqa: S101
    except UniqueViolation as error:
        raise ApiError(409, "INVALID_STATE", "Belge zaten örnek.") from error
    return created


@router.delete("/{example_id}", status_code=204)
def delete_schema_example(schema_version_id: UUID, example_id: UUID, principal: Manager) -> None:
    with principal.transaction() as connection:
        # Süresi geçmiş belge erişime hemen kapanır ve temizlikçinin sırasına girer.
        restored = connection.execute(
            "WITH removed AS (DELETE FROM schema_example"  # noqa: S608
            f" WHERE id = %(example)s AND schema_version_id IN ({VERSIONS})"
            " RETURNING document_id, document_expires_at)"
            " UPDATE document SET expires_at = document_expires_at FROM removed"
            " WHERE id = document_id",
            {"example": example_id, "schema": schema_version_id},
        )
        if restored.rowcount == 0:
            raise not_found()
        principal.audit(connection, "schema.example_removed", "schema", schema_version_id)


def layout(connection: Connection, last: Latest) -> str:
    """Metni worker ilk sonuçla yazar; kişinin düzeltmeleri onu taşımaz."""
    row = connection.execute(
        "SELECT raw_output->>'layout' FROM extraction"
        " WHERE job_id = %s AND raw_output->>'layout' <> '' ORDER BY revision LIMIT 1",
        [last.job_id],
    ).fetchone()
    if row is None:
        raise ApiError(409, "INVALID_STATE", "Belgenin metni yok; bu belge örnek olamaz.")
    if len(row[0]) > MAX_LAYOUT:
        raise ApiError(409, "INVALID_STATE", "Belge örnek olmak için çok uzun.")
    text: str = row[0]
    return text


def answer(connection: Connection, last: Latest) -> dict[str, Any]:
    fields, tables = arrange(read_fields(connection, last.id), last.definition)
    return {
        "fields": {name: value(cell) for name, cell in fields.items()},
        "tables": {
            name: [{key: value(cell) for key, cell in row.items()} for row in rows]
            for name, rows in tables.items()
        },
    }


def value(cell: ExtractedField) -> dict[str, Any]:
    return cell.model_dump(include={"value", "raw_value", "missing_reason"})
