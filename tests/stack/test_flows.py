"""Şema sürümleri ve Flow yönetimi; yeni şemayla işlenen belge."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from docflow_core.seed import demo_id

from tests.samples.others import make_waybill

from .client import SPEC, A, B, Client, assert_matches_contract, code, readable_pdf
from .test_processing import Admin, extraction, finished, stored, upload

pytestmark = pytest.mark.stack

CONTRACTS = Path(__file__).resolve().parents[2] / "packages/contracts"
INVOICE = json.loads((CONTRACTS / "schemas/invoice.v1.json").read_text(encoding="utf-8"))
WAYBILL = json.loads(
    (CONTRACTS / "examples/schema-definition.waybill.json").read_text(encoding="utf-8")
)
FLOW = f"/v1/flows/{demo_id(A, 'flow')}"
ORIGINAL = str(demo_id(A, "schema", "invoice", "1"))


@pytest.fixture(autouse=True)
def restore(admin: Admin) -> Iterator[None]:
    """Demo Flow öteki dosyalarla ortaktır."""
    yield
    admin.execute(
        "UPDATE flow SET name = 'Alış faturaları', status = 'active', retention_days = NULL,"
        " active_schema_version_id = %s WHERE id = %s",
        [ORIGINAL, demo_id(A, "flow")],
    )


def named(definition: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return copy.deepcopy(definition) | {"name": f"sinama_{uuid4().hex}"} | changes


def create(client: Client, definition: dict[str, Any], tenant: str = A) -> dict[str, Any]:
    response = client.call(
        "POST", "/v1/schemas", client.session(tenant), {"definition": definition}
    )
    assert response.status_code == 201, response.text
    assert_matches_contract(response, SPEC["paths"]["/v1/schemas"]["post"])
    created: dict[str, Any] = response.json()
    return created


def publish(client: Client, definition: dict[str, Any], tenant: str = A) -> str:
    identifier: str = create(client, definition, tenant)["id"]
    path = f"/v1/schemas/{identifier}/publish"
    assert client.call("POST", path, client.session(tenant)).status_code == 200
    return identifier


def change(client: Client, **changes: Any) -> Any:
    return client.call("PATCH", FLOW, client.session(A), changes)


def test_version_is_published_once_and_never_reused(client: Client) -> None:
    definition = named(WAYBILL)
    created = create(client, definition)
    assert created["published_at"] is None
    path = f"/v1/schemas/{created['id']}/publish"
    published = client.call("POST", path, client.session(A))
    assert published.json()["published_at"] is not None
    assert published.json()["definition"] == created["definition"]
    assert code(client.call("POST", path, client.session(A))) == (409, "INVALID_STATE")
    body = {"definition": definition}
    again = client.call("POST", "/v1/schemas", client.session(A), body)
    assert code(again) == (409, "INVALID_STATE")
    create(client, definition | {"version": 2})
    create(client, definition, B)


@pytest.mark.parametrize(
    "changes",
    [
        {"fields": []},
        {"fields": [WAYBILL["fields"][0]] * 2},
        {"rules": ["TOTAL_MISMATCH"]},  # faturanın kuralı
        {"rules": ["YOK"]},
        {"version": 0},
        {"name": "Büyük Harf"},
        {"bilinmeyen": 1},
    ],
)
def test_bad_definition_is_refused(client: Client, changes: dict[str, Any]) -> None:
    body = {"definition": named(WAYBILL) | changes}
    response = client.call("POST", "/v1/schemas", client.session(A), body)
    assert code(response) == (422, "VALIDATION_FAILED")


def test_flow_uses_only_published_versions_of_its_own_tenant(client: Client) -> None:
    draft = create(client, named(WAYBILL))["id"]
    foreign = publish(client, named(WAYBILL), B)
    for schema in (draft, foreign, str(uuid4())):
        response = change(client, active_schema_version_id=schema)
        assert code(response) == (422, "VALIDATION_FAILED")
        body = {"name": "Yeni", "active_schema_version_id": schema}
        response = client.call("POST", "/v1/flows", client.session(A), body)
        assert code(response) == (422, "VALIDATION_FAILED")


def test_only_sent_settings_change(client: Client, admin: Admin) -> None:
    before = client.call("GET", FLOW, client.session(A)).json()
    assert change(client, retention_days=7).json() == before | {"retention_days": 7}
    assert change(client, name=" Gider ").json() == before | {"retention_days": 7, "name": "Gider"}
    assert change(client, retention_days=None).json() == before | {"name": "Gider"}
    audit = admin.execute(
        "SELECT metadata FROM audit_event WHERE action = 'flow.updated'"
        " ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    assert audit == ({"changed": ["retention_days"]},)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"name": ""},
        {"name": None},
        {"status": "deleted"},
        {"retention_days": 0},
        {"retention_days": 31},  # çalışma alanının süresi 30 gündür
        {"review_policy": {"auto_approve": True}},
    ],
)
def test_bad_setting_is_refused(client: Client, changes: dict[str, Any]) -> None:
    assert code(change(client, **changes)) == (422, "VALIDATION_FAILED")


def test_archived_flow_takes_no_documents(client: Client) -> None:
    assert change(client, status="archived").json()["status"] == "archived"
    assert code(client.upload(client.session(A))) == (409, "INVALID_STATE")
    change(client, status="active")
    upload(client, readable_pdf())


def test_document_is_read_with_the_new_version(client: Client, admin: Admin) -> None:
    fields = [f for f in INVOICE["fields"] if f["name"] in ("invoice_number", "total")]
    extra = {"name": "order_number", "type": "string", "required": False}
    schema = publish(client, named(INVOICE, fields=[*fields, extra], tables=[]))
    assert change(client, active_schema_version_id=schema).status_code == 200
    document = upload(client, readable_pdf())
    assert finished(client, document)["status"] == "needs_review"
    assert set(stored(admin, document)) == {"invoice_number", "total", "order_number"}


def test_other_type_of_flow_reads_documents_it_cannot_name(client: Client, admin: Admin) -> None:
    """Sınıflandırıcı yalnızca faturayı tanır: irsaliye Flow'unda belge reddedilmez, sorulur."""
    change(client, active_schema_version_id=publish(client, named(WAYBILL)))
    document = upload(client, make_waybill()[0])
    body = finished(client, document)
    assert (body["status"], body["document_type"]) == ("needs_review", "waybill")
    assert "DOCUMENT_TYPE_UNCERTAIN" in extraction(admin, document)[0]
    assert set(stored(admin, document)) >= {"waybill_number", "shipped_at"}
