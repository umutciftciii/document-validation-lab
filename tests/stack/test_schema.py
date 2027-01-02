"""Migration, RLS ve yetkiler (T18). Denetimler tabloları katalogdan okur: yeni tablo da girer."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import yaml
from docflow_core import migrate
from docflow_core.db import tenant_transaction
from docflow_core.seed import TENANTS, demo_id, seed
from psycopg import sql

from .conftest import Stack

pytestmark = pytest.mark.stack

type Connection = psycopg.Connection[Any]

CONTRACTS = Path(__file__).resolve().parents[2] / "packages" / "contracts"
A, B = (demo_id(name) for name in TENANTS)
GLOBAL_TABLES = {"tenant", "user_account"}

ROWS = """
INSERT INTO session (tenant_id, user_id, token_hash, expires_at)
  VALUES (%(tenant)s, %(user)s, decode(md5(random()::text), 'hex'), now() + interval '1 day');
INSERT INTO invitation (tenant_id, email, role, token_hash, created_by, expires_at)
  VALUES (%(tenant)s, 'a@davet.example', 'viewer', sha256(%(tenant)s::text::bytea), %(user)s,
    now() + interval '1 day');
INSERT INTO password_reset (tenant_id, user_id, token_hash, created_by, expires_at)
  VALUES (%(tenant)s, %(user)s, sha256(%(tenant)s::text::bytea), %(user)s,
    now() + interval '1 day');
INSERT INTO api_key (tenant_id, name, prefix, secret_hash, scopes)
  VALUES (%(tenant)s, 'test', %(tenant)s::text, '\\x00', '{documents:read}');
INSERT INTO document (id, tenant_id, flow_id, filename, mime_type, byte_size, sha256,
    object_key, expires_at)
  VALUES (%(id)s, %(tenant)s, %(flow)s, 'a.pdf', 'application/pdf', 1, sha256('a'),
    %(id)s::text, now() + interval '1 day');
INSERT INTO processing_job (id, tenant_id, document_id, attempt)
  VALUES (%(id)s, %(tenant)s, %(id)s, 1);
INSERT INTO extraction (id, tenant_id, document_id, job_id, schema_version_id, revision, status)
  VALUES (%(id)s, %(tenant)s, %(id)s, %(id)s, %(schema)s, 1, 'needs_review');
INSERT INTO schema_example (tenant_id, schema_version_id, document_id, layout, answer,
    document_expires_at)
  VALUES (%(tenant)s, %(schema)s, %(id)s, 'FATURA', '{"fields": {}, "tables": {}}',
    now() + interval '2 days');
INSERT INTO extracted_field (tenant_id, extraction_id, path, value_type, value, evidence_source,
    page, validation)
  VALUES (%(tenant)s, %(id)s, 'total', 'decimal', '"120.00"', 'ocr', 1,
    '{"passed": true, "codes": []}');
INSERT INTO extraction (tenant_id, document_id, job_id, schema_version_id, revision, status)
  VALUES (%(tenant)s, %(id)s, %(id)s, %(schema)s, 2, 'needs_review');
INSERT INTO review_change (tenant_id, document_id, revision, path, new_value, actor_type, actor_id)
  VALUES (%(tenant)s, %(id)s, 2, 'total', '"1.00"', 'user', %(user)s);
INSERT INTO outbox_event (tenant_id, topic, payload) VALUES (%(tenant)s, 'job.queued', '{}');
INSERT INTO idempotency_record (tenant_id, endpoint, key, request_hash, expires_at)
  VALUES (%(tenant)s, 'documents', 'k', '\\x00', now() + interval '1 day');
INSERT INTO audit_event (tenant_id, actor_type, action, object_type)
  VALUES (%(tenant)s, 'system', 'test', 'document');
INSERT INTO webhook_endpoint (id, tenant_id, url, secret_ciphertext, subscribed_events)
  VALUES (%(id)s, %(tenant)s, 'https://a.invalid', '\\x00', '{document.failed}');
INSERT INTO webhook_event (id, tenant_id, document_id, job_id, type)
  VALUES (%(id)s, %(tenant)s, %(id)s, %(id)s, 'document.failed');
INSERT INTO webhook_delivery (tenant_id, endpoint_id, event_id, attempt, status)
  VALUES (%(tenant)s, %(id)s, %(id)s, 1, 'dead');
INSERT INTO usage_event (tenant_id, document_id, pages) VALUES (%(tenant)s, %(id)s, 1);
"""


def connect(stack: Stack, role: str, password: str) -> Connection:
    return psycopg.connect(stack.database_url(role, password), autocommit=True)


@pytest.fixture(scope="module")
def admin(stack: Stack) -> Iterator[Connection]:
    """Süper kullanıcı: RLS'i aşar; hazırlık ve katalog sorguları için."""
    with connect(stack, "postgres", "POSTGRES_PASSWORD") as connection:
        yield connection


@pytest.fixture(scope="module")
def documents(admin: Connection) -> dict[UUID, UUID]:
    return fill(admin)


def fill(admin: Connection) -> dict[UUID, UUID]:
    """Her tabloya iki tenant için birer satır koyar; belge kimliklerini döner."""
    ids = {A: uuid4(), B: uuid4()}
    for name in TENANTS:
        values = {
            "tenant": demo_id(name),
            "user": demo_id(name, "viewer"),
            "flow": demo_id(name, "flow"),
            "schema": demo_id(name, "schema", "invoice", "1"),
            "id": ids[demo_id(name)],
        }
        for statement in filter(str.strip, ROWS.split(";\n")):
            admin.execute(statement.encode(), values)
    return ids


@pytest.fixture
def app(stack: Stack, documents: dict[UUID, UUID]) -> Iterator[Connection]:
    with connect(stack, "docflow_app", "DOCFLOW_APP_PASSWORD") as connection:
        yield connection


def tables(admin: Connection) -> set[str]:
    rows = admin.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
        " AND relkind = 'r' AND relname <> 'alembic_version'"
    )
    return {row[0] for row in rows}


def count(connection: Connection, table: str, where: str = "true") -> int:
    query = sql.SQL("SELECT count(*) FROM {} WHERE {}").format(
        sql.Identifier(table),
        sql.SQL(where),
    )
    row = connection.execute(query).fetchone()
    assert row is not None
    return int(row[0])


def readable(app: Connection, admin: Connection) -> set[str]:
    rows = admin.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
        " AND relkind = 'r' AND has_any_column_privilege('docflow_app', oid, 'SELECT')"
    )
    return {row[0] for row in rows}


def test_every_table_is_protected(admin: Connection) -> None:
    rows = admin.execute(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, o.rolname,"
        "  EXISTS (SELECT FROM pg_attribute a WHERE a.attrelid = c.oid"
        "    AND a.attname = 'tenant_id' AND a.attnotnull),"
        "  EXISTS (SELECT FROM pg_policy p WHERE p.polrelid = c.oid"
        "    AND p.polname = 'tenant_isolation')"
        " FROM pg_class c JOIN pg_roles o ON o.oid = c.relowner"
        " WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'"
        " AND c.relname <> 'alembic_version'"
    ).fetchall()
    assert len(rows) == 22
    for name, enabled, forced, owner, has_tenant, has_policy in rows:
        assert enabled, name
        assert has_policy, name
        assert owner == "docflow_owner", name
        assert has_tenant is (name not in GLOBAL_TABLES), name
        assert forced is (name not in GLOBAL_TABLES), name


def test_foreign_keys_between_tenant_tables_are_composite(admin: Connection) -> None:
    rows = admin.execute(
        "SELECT c.conrelid::regclass::text, c.confrelid::regclass::text,"
        "  ARRAY(SELECT attname::text FROM pg_attribute"
        "    WHERE attrelid = c.conrelid AND attnum = ANY (c.conkey))"
        " FROM pg_constraint c WHERE c.contype = 'f'"
    ).fetchall()
    assert rows
    for table, target, columns in rows:
        if target not in GLOBAL_TABLES:
            assert "tenant_id" in columns, f"{table} → {target}"


def test_no_context_means_no_rows(app: Connection, admin: Connection) -> None:
    for table in tables(admin):
        assert count(admin, table) >= 2, f"{table}: ROWS bu tabloyu doldurmuyor"
    for table in readable(app, admin):
        assert count(app, table) == 0, table


def test_tenant_sees_only_its_rows(app: Connection, admin: Connection) -> None:
    for table in readable(app, admin):
        column = "id" if table == "tenant" else "tenant_id"
        with tenant_transaction(app, A):
            visible = count(app, table)
            if table != "user_account":
                assert count(app, table, f"{column} <> '{A}'") == 0, table
        expected = (
            count(admin, "membership", f"tenant_id = '{A}'")
            if table == "user_account"
            else count(admin, table, f"{column} = '{A}'")
        )
        assert visible == expected > 0, table


def test_context_ends_with_transaction(app: Connection) -> None:
    with tenant_transaction(app, A):
        assert count(app, "document") > 0
    assert count(app, "document") == 0
    with pytest.raises(ZeroDivisionError), tenant_transaction(app, A):
        raise ZeroDivisionError
    assert count(app, "document") == 0


def test_context_cannot_be_nested(app: Connection) -> None:
    with tenant_transaction(app, A), pytest.raises(RuntimeError), tenant_transaction(app, B):
        pass


def test_cannot_write_into_other_tenant(app: Connection, documents: dict[UUID, UUID]) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tenant_transaction(app, A):
        app.execute(
            "INSERT INTO audit_event (tenant_id, actor_type, action, object_type)"
            " VALUES (%s, 'system', 'x', 'x')",
            [B],
        )
    with tenant_transaction(app, A):
        changed = app.execute("UPDATE document SET status = 'failed' WHERE id = %s", [documents[B]])
        assert changed.rowcount == 0


def test_own_tax_ids_change_only_in_context(app: Connection, admin: Connection) -> None:
    with tenant_transaction(app, A):
        changed = app.execute("UPDATE tenant SET tax_ids = '{1234567890}'")
        assert changed.rowcount == 1
    rows = admin.execute("SELECT id, tax_ids FROM tenant WHERE id = ANY(%s)", [[A, B]]).fetchall()
    assert dict(rows) == {A: ["1234567890"], B: []}
    admin.execute("UPDATE tenant SET tax_ids = '{}'")


def test_cross_tenant_foreign_key_is_rejected(
    admin: Connection, documents: dict[UUID, UUID]
) -> None:
    """RLS'i aşan rol bile A'nın işini B'nin belgesine bağlayamaz."""
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        admin.execute(
            "INSERT INTO processing_job (tenant_id, document_id, attempt) VALUES (%s, %s, 9)",
            [A, documents[B]],
        )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE extracted_field SET value = '1'",
        "UPDATE extraction SET revision = 2",
        "UPDATE review_change SET new_value = '1'",
        "UPDATE webhook_endpoint SET url = 'https://b.invalid'",
        "UPDATE webhook_event SET type = 'document.failed'",
        "UPDATE document_schema SET definition = '{}'",
        "UPDATE document SET tenant_id = tenant_id",
        "UPDATE audit_event SET action = 'x'",
        "DELETE FROM audit_event",
        "SELECT password_hash FROM user_account",
        "SELECT * FROM outbox_event",
        "INSERT INTO tenant (name) VALUES ('x')",
        "UPDATE tenant SET name = 'x'",
        "ALTER TABLE document DISABLE ROW LEVEL SECURITY",
        "SET ROLE docflow_owner",
        "SET ROLE docflow_auth",
    ],
)
def test_application_role_lacks_privilege(app: Connection, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tenant_transaction(app, A):
        app.execute(statement.encode())


def test_dispatcher_sees_only_queue_data(stack: Stack, documents: dict[UUID, UUID]) -> None:
    with connect(stack, "docflow_dispatcher", "DOCFLOW_DISPATCHER_PASSWORD") as connection:
        # Çalışan gönderici kayıtları her an işaretleyebilir; `dispatched_at` aranmaz.
        rows = connection.execute("SELECT DISTINCT tenant_id FROM outbox_event")
        assert {A, B} <= {row[0] for row in rows}
        with connection.transaction():
            connection.execute("SELECT id FROM outbox_event FOR UPDATE SKIP LOCKED")
        connection.execute(
            "SELECT id, tenant_id, status, locked_until, error_code FROM processing_job"
        )
        connection.execute("SELECT id, tenant_id, next_retry_at FROM webhook_delivery")
        for statement in (
            b"SELECT * FROM document",
            b"SELECT filename FROM document",
            b"UPDATE document SET deleted_at = now()",
            b"SELECT endpoint_id FROM webhook_delivery",
            b"UPDATE webhook_delivery SET status = 'dead'",
            b"SELECT value FROM extracted_field",
            b"SELECT secret_ciphertext FROM webhook_endpoint",
            b"SELECT versions FROM processing_job",
            b"SELECT request_id FROM processing_job",
            b"UPDATE processing_job SET status = 'failed'",
            b"SELECT name FROM tenant",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)


@pytest.mark.parametrize(
    ("value", "reason", "source", "valid"),
    [
        ('"1"', None, "ocr", True),
        ('"1"', None, None, True),
        (None, "not_found", None, True),
        (None, None, None, False),
        ("null", None, None, False),
        ('"1"', "not_found", "ocr", False),
        (None, "not_found", "ocr", False),
    ],
)
def test_missing_value_needs_reason(
    app: Connection,
    documents: dict[UUID, UUID],
    value: str | None,
    reason: str | None,
    source: str | None,
    valid: bool,
) -> None:
    def insert() -> None:
        with tenant_transaction(app, A):
            app.execute(
                "INSERT INTO extracted_field (tenant_id, extraction_id, path, value_type, value,"
                " missing_reason, evidence_source, validation)"
                " VALUES (%s, %s, %s, 'string', %s, %s, %s, '{}')",
                [A, documents[A], str(uuid4()), value, reason, source],
            )

    if valid:
        insert()
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            insert()


def test_auto_approve_cannot_be_enabled(admin: Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("""UPDATE flow SET review_policy = '{"auto_approve": true}'""")


def test_checks_match_contract_enums(admin: Connection) -> None:
    spec = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
    schemas = spec["components"]["schemas"]
    expected = {
        ("membership", "role"): schemas["Role"]["enum"],
        ("api_key", "scopes"): schemas["ApiScope"]["enum"],
        ("document", "status"): schemas["DocumentStatus"]["enum"],
        ("document", "mime_type"): schemas["Document"]["properties"]["mime_type"]["enum"],
        ("processing_job", "status"): schemas["JobStatus"]["enum"],
        ("processing_job", "stage"): schemas["JobStage"]["enum"],
        ("extraction", "status"): schemas["ExtractionResult"]["properties"]["status"]["enum"],
        ("extracted_field", "value_type"): schemas["ValueType"]["enum"],
        ("extracted_field", "evidence_source"): schemas["EvidenceSource"]["enum"],
        ("extracted_field", "missing_reason"): schemas["MissingReason"]["enum"],
        ("flow", "status"): schemas["Flow"]["properties"]["status"]["enum"],
    }
    for (table, column), values in expected.items():
        rows = admin.execute(
            "SELECT DISTINCT m[1] FROM pg_constraint c JOIN pg_attribute a"
            "  ON a.attrelid = c.conrelid AND c.conkey = ARRAY[a.attnum],"
            " regexp_matches(pg_get_constraintdef(c.oid), '''([^'']+)''::text', 'g') m"
            " WHERE c.contype = 'c' AND c.conrelid = %s::regclass AND a.attname = %s",
            [table, column],
        )
        assert {row[0] for row in rows} == set(values), f"{table}.{column}"


def keep_examples_round_trip(stack: Stack, name: str, url: str) -> None:
    """0018: var olan örneğin belgesi süresiz olur; geri alınca kendi tarihi döner."""
    dates = (
        "SELECT d.expires_at = 'infinity', e.document_expires_at > now() + interval '1 day'"
        " FROM document d JOIN schema_example e ON e.document_id = d.id"
    )
    target = (
        stack.database_url("postgres", "POSTGRES_PASSWORD").removesuffix("/docflow") + f"/{name}"
    )
    with psycopg.connect(target, autocommit=True) as admin:
        fill(admin)
        migrate.run(url, "downgrade", "0017")
        restored = admin.execute("SELECT expires_at > now() + interval '1 day' FROM document")
        assert restored.fetchall() == [(True,), (True,)]
        migrate.run(url, "upgrade", "head")
        assert admin.execute(dates).fetchall() == [(True, True), (True, True)]


def test_migration_and_seed_round_trip(stack: Stack, admin: Connection) -> None:
    """Ayrı veritabanında ileri, geri, ileri; demo verisi iki kez."""
    name = "docflow_migration_test"
    admin.execute(f"CREATE DATABASE {name} OWNER docflow_owner".encode())
    try:
        url = stack.owner_url.removesuffix("/docflow") + f"/{name}"
        with psycopg.connect(url, autocommit=True) as connection:
            migrate.run(url, "upgrade", "head")
            created = tables(connection)
            assert len(created) == 22
            migrate.run(url, "downgrade", "base")
            assert tables(connection) == set()
            leftovers = connection.execute(
                "SELECT proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace"
            )
            assert leftovers.fetchall() == []
            migrate.run(url, "upgrade", "head")
            assert tables(connection) == created
            invoice = json.loads((CONTRACTS / "schemas" / "invoice.v1.json").read_text("utf-8"))
            for _ in range(2):
                seed(connection, invoice, "demo")
            assert count(connection, "user_account") == 10
            with tenant_transaction(connection, A):
                assert count(connection, "flow") == 1
        keep_examples_round_trip(stack, name, url)
    finally:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)".encode())
