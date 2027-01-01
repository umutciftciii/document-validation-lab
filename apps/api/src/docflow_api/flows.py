"""Flow'lar: `/v1/flows`. Silinmez, arşivlenir; arşivdeki Flow yeni belge almaz."""

from typing import Annotated, Any, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends
from psycopg.rows import class_row
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from docflow_api.access import EVERYONE, MANAGERS, Access, Connection, Principal
from docflow_api.errors import invalid, not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql

router = APIRouter(prefix="/v1/flows")
Reader = Annotated[Principal, Depends(Access("flows:read", EVERYONE))]
Manager = Annotated[Principal, Depends(Access("flows:write", MANAGERS))]
type FlowName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
type RetentionDays = Annotated[int, Field(ge=1, le=3650)]
MAX_FLOWS = 50
COLUMNS = "id, name, status, active_schema_version_id, review_policy, retention_days, created_at"


class ReviewPolicy(BaseModel):
    auto_approve: Literal[False]


class Flow(Item):
    name: str
    status: Literal["active", "archived"]
    active_schema_version_id: UUID
    review_policy: ReviewPolicy
    retention_days: int | None


class FlowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: FlowName
    active_schema_version_id: UUID
    retention_days: RetentionDays | None = None


class FlowUpdate(BaseModel):
    """Yalnızca gönderilen alanlar değişir; `retention_days: null` varsayılana döndürür."""

    model_config = ConfigDict(extra="forbid")

    name: FlowName | None = None
    status: Literal["active", "archived"] | None = None
    active_schema_version_id: UUID | None = None
    retention_days: RetentionDays | None = None

    @model_validator(mode="after")
    def something_changes(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("değişiklik yok")
        if any(getattr(self, name) is None for name in self.model_fields_set - {"retention_days"}):
            raise ValueError("boş bırakılamaz")
        return self


@router.get("")
def list_flows(principal: Reader, request: Annotated[PageRequest, Depends()]) -> Page[Flow]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(Flow))
            .execute(f"SELECT {COLUMNS} FROM flow{page_sql()}", request.parameters)  # noqa: S608
            .fetchall()
        )
    return request.page(rows)


@router.get("/{flow_id}")
def get_flow(flow_id: UUID, principal: Reader) -> Flow:
    with principal.transaction() as connection:
        flow = (
            connection.cursor(row_factory=class_row(Flow))
            .execute(f"SELECT {COLUMNS} FROM flow WHERE id = %s", [flow_id])  # noqa: S608
            .fetchone()
        )
    if flow is None:
        raise not_found()
    return flow


@router.post("", status_code=201)
def create_flow(body: FlowCreate, principal: Manager) -> Flow:
    given = body.model_dump(exclude_unset=True)
    with principal.transaction() as connection:
        principal.limit(connection, "flow", MAX_FLOWS)
        check(connection, given)
        flow = (
            connection.cursor(row_factory=class_row(Flow))
            .execute(
                "INSERT INTO flow"  # noqa: S608
                " (tenant_id, name, active_schema_version_id, retention_days)"
                f" VALUES (%s, %s, %s, %s) RETURNING {COLUMNS}",
                [
                    principal.tenant_id,
                    body.name,
                    body.active_schema_version_id,
                    given.get("retention_days"),
                ],
            )
            .fetchone()
        )
        assert flow is not None  # noqa: S101
        principal.audit(connection, "flow.created", "flow", flow.id)
    return flow


@router.patch("/{flow_id}")
def update_flow(flow_id: UUID, body: FlowUpdate, principal: Manager) -> Flow:
    """Yeni ayar, bundan sonra yüklenen belgelere uygulanır; şema ise sırada bekleyenlere de."""
    given = body.model_dump(exclude_unset=True)
    with principal.transaction() as connection:
        known = connection.execute("SELECT FROM flow WHERE id = %s FOR UPDATE", [flow_id])
        if known.fetchone() is None:
            raise not_found()
        check(connection, given)
        changes = ", ".join(f"{name} = %({name})s" for name in given)
        flow = (
            connection.cursor(row_factory=class_row(Flow))
            .execute(
                f"UPDATE flow SET {changes} WHERE id = %(id)s RETURNING {COLUMNS}",  # noqa: S608
                given | {"id": flow_id},
            )
            .fetchone()
        )
        assert flow is not None  # noqa: S101
        principal.audit(connection, "flow.updated", "flow", flow_id, {"changed": sorted(given)})
    return flow


def check(connection: Connection, given: dict[str, Any]) -> None:
    if (schema := given.get("active_schema_version_id")) is not None:
        published = connection.execute(
            "SELECT FROM document_schema WHERE id = %s AND published_at IS NOT NULL", [schema]
        )
        if published.fetchone() is None:
            raise invalid("Şema sürümü yok veya yayımlanmamış.")
    if (days := given.get("retention_days")) is not None:
        longest = connection.execute("SELECT retention_default_days FROM tenant").fetchone()
        if longest is None or days > longest[0]:
            raise invalid("Saklama süresi çalışma alanının süresinden uzun olamaz.")
