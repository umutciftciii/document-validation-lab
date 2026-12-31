"""Flow okuma uçları: `/v1/flows`."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from psycopg.rows import class_row
from pydantic import BaseModel

from docflow_api.access import EVERYONE, Access, Principal
from docflow_api.errors import not_found
from docflow_api.pagination import Item, Page, PageRequest, page_sql

router = APIRouter(prefix="/v1/flows")
Reader = Annotated[Principal, Depends(Access("flows:read", EVERYONE))]
COLUMNS = "id, name, status, active_schema_version_id, review_policy, retention_days, created_at"


class ReviewPolicy(BaseModel):
    auto_approve: Literal[False]


class Flow(Item):
    name: str
    status: Literal["active", "archived"]
    active_schema_version_id: UUID
    review_policy: ReviewPolicy
    retention_days: int | None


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
