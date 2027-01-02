"""Yerel demo verisi: iki tenant, her rolden bir kullanıcı, fatura şeması ve bir Flow.

`python -m docflow_core.seed <invoice.v1.json>`. Tekrar çalıştırmak kayıt çoğaltmaz.
Kullanıcıların ortak parolası DOCFLOW_DEMO_PASSWORD'dur; production'da çalıştırılmaz.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import psycopg
from psycopg.types.json import Jsonb

from docflow_core.db import tenant_transaction
from docflow_core.passwords import hash_password, verify_password

NAMESPACE = UUID("6f1d0c1e-4b0a-4b3e-9a55-0d0cf10a0001")
TENANTS = ("Demo A", "Demo B")
ROLES = ("owner", "admin", "reviewer", "developer", "viewer")


def demo_id(*parts: str) -> UUID:
    return uuid5(NAMESPACE, "/".join(parts))


def install_invoices(
    connection: psycopg.Connection[Any],
    tenant_id: UUID,
    definition: dict[str, Any],
    schema_id: UUID,
    flow_id: UUID,
) -> None:
    """Fatura şeması ve onu kullanan Flow; yeni çalışma alanı bunlarla başlar."""
    connection.execute(
        "INSERT INTO document_schema"
        " (id, tenant_id, name, version, document_type, definition, published_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, now()) ON CONFLICT DO NOTHING",
        [
            schema_id,
            tenant_id,
            definition["name"],
            definition["version"],
            definition["document_type"],
            Jsonb(definition),
        ],
    )
    connection.execute(
        "INSERT INTO flow (id, tenant_id, name, active_schema_version_id)"
        " VALUES (%s, %s, 'Alış faturaları', %s) ON CONFLICT DO NOTHING",
        [flow_id, tenant_id, schema_id],
    )


def seed(connection: psycopg.Connection[Any], definition: dict[str, Any], password: str) -> None:
    password_hash = hash_password(password)
    for name in TENANTS:
        tenant_id = demo_id(name)
        slug = name.lower().replace(" ", "-")
        with tenant_transaction(connection, tenant_id):
            connection.execute(
                "INSERT INTO tenant (id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [tenant_id, name],
            )
            for role in ROLES:
                user_id = demo_id(name, role)
                connection.execute(
                    "INSERT INTO user_account (id, email) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    [user_id, f"{role}@{slug}.example"],
                )
                current = connection.execute(
                    "SELECT password_hash FROM user_account WHERE id = %s", [user_id]
                ).fetchone()
                if current is None or not verify_password(current[0], password):
                    connection.execute(
                        "UPDATE user_account SET password_hash = %s WHERE id = %s",
                        [password_hash, user_id],
                    )
                connection.execute(
                    "INSERT INTO membership VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    [tenant_id, user_id, role],
                )
            install_invoices(
                connection,
                tenant_id,
                definition,
                demo_id(name, "schema", definition["name"], str(definition["version"])),
                demo_id(name, "flow"),
            )


if __name__ == "__main__":
    if not (shared := os.environ["DOCFLOW_DEMO_PASSWORD"]):
        sys.exit("DOCFLOW_DEMO_PASSWORD boş; `make up` .env dosyasını tamamlar.")
    invoice = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    with psycopg.connect(os.environ["DOCFLOW_MIGRATION_DATABASE_URL"], autocommit=True) as db:
        seed(db, invoice, shared)
