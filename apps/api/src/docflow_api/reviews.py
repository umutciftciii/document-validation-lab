"""Düzeltme ve karar: `/v1/reviews/{document_id}`."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from docflow_contracts.types import FieldValue
from docflow_core.revisions import Revision, write_revision
from docflow_core.webhooks import emit
from docflow_validation.basic import VALIDATOR_REASONS, BasicValidator
from fastapi import APIRouter, Depends
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from docflow_api.access import Access, Connection, Principal
from docflow_api.corrections import Edit, ReviewRequest, correct
from docflow_api.documents import (
    DocumentAccepted,
    enqueue_again,
    lock_document,
    require_document,
)
from docflow_api.errors import ApiError
from docflow_api.pagination import Item, Page, PageRequest, page_sql
from docflow_api.results import ExtractionResult, Latest, as_result, latest_revision, read_fields

router = APIRouter(prefix="/v1/reviews/{document_id}")
Reviewer = Annotated[
    Principal, Depends(Access("reviews:write", frozenset({"owner", "admin", "reviewer"})))
]
HistoryReader = Annotated[
    Principal, Depends(Access("results:read", frozenset({"owner", "admin", "reviewer", "viewer"})))
]
COLUMNS = "id, revision, path, old_value, new_value, actor_type, actor_id, reason, created_at"
OF_DOCUMENT = "document_id = %(document)s"
VALIDATOR = BasicValidator()
DECISIONS = {"approve": "approved", "reject": "rejected"}


class TypeConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1, strict=True)


class ReviewChange(Item):
    revision: int
    path: str
    old_value: str | int | bool | None
    new_value: str | int | bool | None
    actor_type: Literal["user", "api_key"]
    actor_id: UUID
    reason: str | None
    created_at: datetime


@router.patch("")
def review_document(
    document_id: UUID, body: ReviewRequest, principal: Reviewer
) -> ExtractionResult:
    with principal.transaction() as connection:
        last = open_for_review(connection, document_id, body.expected_revision)
        if body.action != "reject" and not last.supported:
            raise ApiError(409, "INVALID_STATE", "Desteklenmeyen belge yalnızca reddedilebilir.")
        edits = _save(connection, principal, last, body)
        if body.action in DECISIONS:
            _decide(connection, principal, last, body)
        principal.audit(
            connection,
            f"document.{DECISIONS.get(body.action, 'corrected')}",
            "document",
            document_id,
            {"revision": last.revision + bool(edits), "changes": len(edits)},
        )
        return as_result(connection, latest_revision(connection, document_id))


@router.post("/confirm-type", status_code=202)
def confirm_document_type(
    document_id: UUID, body: TypeConfirmation, principal: Reviewer
) -> DocumentAccepted:
    """Başka tür sayılan belgeyi, kişinin kararıyla Flow'un türünde yeniden işler."""
    with principal.transaction() as connection:
        last = open_for_review(connection, document_id, body.expected_revision)
        if last.supported:
            raise ApiError(409, "INVALID_STATE", "Belge zaten Flow'un türünde işlendi.")
        accepted = enqueue_again(connection, principal, document_id, type_confirmed=True)
        principal.audit(
            connection,
            "document.type_confirmed",
            "document",
            document_id,
            {"revision": last.revision},
        )
    return accepted


def open_for_review(connection: Connection, document_id: UUID, expected_revision: int) -> Latest:
    """Belgeyi kilitler; kişinin gördüğü sonuç son sonuç değilse veya karar verilmişse reddeder."""
    status = lock_document(connection, document_id)
    if status in {"queued", "processing", "failed"}:
        raise ApiError(409, "RESULT_NOT_READY", "Belgenin sonucu yok; durumuna bakın.")
    last = latest_revision(connection, document_id)
    if last.revision != expected_revision:
        raise ApiError(
            409,
            "REVISION_CONFLICT",
            "Belge bu arada değişti; son hâline bakın.",
            {"revision": last.revision},
        )
    if status != "needs_review":
        raise ApiError(409, "INVALID_STATE", "Belge hakkında karar verilmiş.")
    return last


def _save(
    connection: Connection, principal: Principal, last: Latest, body: ReviewRequest
) -> list[Edit]:
    """Değişen bir şey yoksa revizyon açmaz."""
    if not body.changes and not body.removed_rows:
        return []
    cells = {
        path: FieldValue.model_validate(
            cell.model_dump(
                include={"value", "raw_value", "missing_reason", "confidence", "evidence"}
            )
        )
        for path, cell in read_fields(connection, last.id).items()
    }
    kept = [reason for reason in last.reasons if reason not in VALIDATOR_REASONS]
    extraction, edits = correct(cells, body, last.definition, kept)
    if not edits:
        return []
    own = connection.execute(
        "SELECT tax_ids FROM tenant WHERE id = %s", [principal.tenant_id]
    ).fetchone()
    codes: list[str] = (last.raw_output or {}).get("codes", [])
    result = VALIDATOR.validate(extraction, last.definition, own[0] if own else (), codes)
    revision = Revision(
        tenant_id=principal.tenant_id,
        document_id=last.document_id,
        job_id=last.job_id,
        schema_version_id=last.schema_version_id,
        number=last.revision + 1,
        codes=codes,
        created_by=principal.actor_id if principal.actor_type == "user" else None,
    )
    write_revision(connection, revision, result)
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO review_change (tenant_id, document_id, revision, path, old_value,"
            " new_value, actor_type, actor_id, reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                [
                    principal.tenant_id,
                    last.document_id,
                    revision.number,
                    edit.path,
                    *(None if value is None else Jsonb(value) for value in (edit.old, edit.new)),
                    principal.actor_type,
                    principal.actor_id,
                    body.reason,
                ]
                for edit in edits
            ],
        )
    return edits


def _decide(
    connection: Connection, principal: Principal, last: Latest, body: ReviewRequest
) -> None:
    status = DECISIONS[body.action]
    approved = body.action == "approve"
    values: dict[str, Any] = {
        "status": status,
        "document": last.document_id,
        "approved": approved,
        "by": principal.actor_id if approved and principal.actor_type == "user" else None,
        "reason": body.reason,
    }
    connection.execute(
        "UPDATE extraction SET status = %(status)s, decision_reason = %(reason)s,"
        " verified_at = CASE WHEN %(approved)s THEN now() END, verified_by = %(by)s"
        " WHERE document_id = %(document)s AND revision ="
        "  (SELECT max(revision) FROM extraction WHERE document_id = %(document)s)",
        values,
    )
    connection.execute(
        "UPDATE document SET status = %(status)s, updated_at = now() WHERE id = %(document)s",
        values,
    )
    emit(connection, principal.tenant_id, last.document_id, last.job_id, status)


@router.get("/changes")
def list_review_changes(
    document_id: UUID, principal: HistoryReader, request: Annotated[PageRequest, Depends()]
) -> Page[ReviewChange]:
    with principal.transaction() as connection:
        require_document(connection, document_id)
        rows = (
            connection.cursor(row_factory=class_row(ReviewChange))
            .execute(
                f"SELECT {COLUMNS} FROM review_change{page_sql(OF_DOCUMENT)}",  # noqa: S608
                request.parameters | {"document": document_id},
            )
            .fetchall()
        )
    return request.page(rows)
