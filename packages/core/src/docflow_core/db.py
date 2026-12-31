"""Tenant bağlamlı veritabanı işlemi."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg


@contextmanager
def tenant_transaction(
    connection: psycopg.Connection[Any], tenant_id: UUID
) -> Iterator[psycopg.Connection[Any]]:
    """RLS bağlamını yalnızca bu işlem süresince kurar; bağlantı havuza bağlamsız döner."""
    if connection.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise RuntimeError("tenant bağlamı açık bir işlemin içinde kurulamaz")
    with connection.transaction():
        connection.execute("SELECT set_config('docflow.tenant_id', %s, true)", [str(tenant_id)])
        yield connection
