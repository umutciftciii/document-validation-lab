"""Çıkarım şeması sürümleri: `/v1/schemas`. Yayımlanan sürüm değişmez, yenisi eklenir."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from docflow_contracts.types import DocumentSchema
from docflow_validation.basic import rules_for
from fastapi import APIRouter, Depends
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, field_validator

from docflow_api.access import EVERYONE, MANAGERS, Access, Principal
from docflow_api.errors import ApiError, not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql

router = APIRouter(prefix="/v1/schemas")
Reader = Annotated[Principal, Depends(Access("schemas:read", EVERYONE))]
Manager = Annotated[Principal, Depends(Access("schemas:write", MANAGERS))]
COLUMNS = "id, definition, published_at, created_at"
MAX_VERSIONS = 200


class SchemaVersion(Item):
    definition: DocumentSchema
    published_at: datetime | None


class SchemaVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition: DocumentSchema

    @field_validator("definition")
    @classmethod
    def rules_exist(cls, value: DocumentSchema) -> DocumentSchema:
        """Bilinmeyen kural hiç çalışmaz; yazım hatası denetimi sessizce kapatırdı."""
        if set(value.rules) - rules_for(value.document_type):
            raise ValueError("bu belge türünde olmayan kural")
        return value


@router.get("")
def list_schema_versions(
    principal: Reader, request: Annotated[PageRequest, Depends()]
) -> Page[SchemaVersion]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(SchemaVersion))
            .execute(
                f"SELECT {COLUMNS} FROM document_schema{page_sql()}",  # noqa: S608
                request.parameters,
            )
            .fetchall()
        )
    return request.page(rows)


@router.post("", status_code=201)
def create_schema_version(body: SchemaVersionCreate, principal: Manager) -> SchemaVersion:
    definition = body.definition
    try:
        with principal.transaction() as connection:
            principal.limit(connection, "document_schema", MAX_VERSIONS)
            created = (
                connection.cursor(row_factory=class_row(SchemaVersion))
                .execute(
                    "INSERT INTO document_schema"  # noqa: S608
                    " (tenant_id, name, version, document_type, definition)"
                    f" VALUES (%s, %s, %s, %s, %s) RETURNING {COLUMNS}",
                    [
                        principal.tenant_id,
                        definition.name,
                        definition.version,
                        definition.document_type,
                        Jsonb(definition.model_dump()),
                    ],
                )
                .fetchone()
            )
            assert created is not None  # noqa: S101
            metadata = {"name": definition.name, "version": definition.version}
            principal.audit(connection, "schema.created", "schema", created.id, metadata)
    except UniqueViolation as error:
        raise ApiError(409, "INVALID_STATE", "Bu adda ve sürümde bir şema var.") from error
    return created


@router.post("/{schema_version_id}/publish")
def publish_schema_version(schema_version_id: UUID, principal: Manager) -> SchemaVersion:
    with principal.transaction() as connection:
        published = (
            connection.cursor(row_factory=class_row(SchemaVersion))
            .execute(
                "UPDATE document_schema SET published_at = now()"  # noqa: S608
                f" WHERE id = %s AND published_at IS NULL RETURNING {COLUMNS}",
                [schema_version_id],
            )
            .fetchone()
        )
        if published is None:
            known = connection.execute(
                "SELECT FROM document_schema WHERE id = %s", [schema_version_id]
            )
            if known.fetchone() is None:
                raise not_found()
            raise ApiError(409, "INVALID_STATE", "Şema sürümü zaten yayımlanmış.")
        principal.audit(connection, "schema.published", "schema", published.id)
    return published
