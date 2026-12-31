"""İmleçli sayfalama: en yeni önce, (created_at, id) sırasıyla."""

import base64
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel

from docflow_api.errors import invalid


class Item(BaseModel):
    id: UUID
    created_at: datetime


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class PageRequest:
    def __init__(
        self,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> None:
        self.limit = limit
        self.after: tuple[datetime, UUID] | None = None
        if cursor is not None:
            try:
                created_at, identifier = json.loads(base64.urlsafe_b64decode(cursor))
                self.after = (datetime.fromisoformat(created_at), UUID(identifier))
            except (ValueError, TypeError, AttributeError) as error:
                raise invalid("Sayfa imleci geçersiz.") from error

    @property
    def parameters(self) -> dict[str, Any]:
        """`page_sql` parçasının değerleri. Devamı olup olmadığı fazladan bir satırla anlaşılır."""
        created_at, identifier = self.after or (None, None)
        return {"after": created_at, "after_id": identifier, "count": self.limit + 1}

    def page[T: Item](self, rows: Sequence[T]) -> Page[T]:
        items = list(rows[: self.limit])
        cursor = None
        if len(rows) > self.limit:
            last = [items[-1].created_at.isoformat(), str(items[-1].id)]
            cursor = base64.urlsafe_b64encode(json.dumps(last).encode()).decode()
        return Page(items=items, next_cursor=cursor)


def page_sql(*conditions: str) -> str:
    """Koşullar sabit SQL parçalarıdır; değerler parametreyle verilir."""
    after = "(%(after)s::timestamptz IS NULL OR (created_at, id) < (%(after)s, %(after_id)s::uuid))"
    where = " AND ".join([*conditions, after])
    return f" WHERE {where} ORDER BY created_at DESC, id DESC LIMIT %(count)s"
