"""Belge tanıtma: onaylanan belge örnek olur, başka tenant görmez, belgesiyle birlikte silinir."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from docflow_core.seed import demo_id

from .client import SPEC, A, B, Client, assert_matches_contract, code
from .conftest import eventually
from .test_processing import Admin
from .test_reviews import processed, review

pytestmark = pytest.mark.stack

SCHEMA = demo_id(A, "schema", "invoice", "1")
PATH = f"/v1/schemas/{SCHEMA}/examples"
PATHS = SPEC["paths"]
COLLECTION = PATHS["/v1/schemas/{schema_version_id}/examples"]


def add(client: Client, document: str, role: str = "owner", tenant: str = A) -> Any:
    return client.call("POST", PATH, client.session(tenant, role), {"document_id": document})


def listed(client: Client) -> list[str]:
    response = client.call("GET", PATH, client.session(A, "viewer"))
    assert_matches_contract(response, COLLECTION["get"])
    return [item["document_id"] for item in response.json()["items"]]


def approved(client: Client) -> str:
    document, _ = processed(client)
    assert review(client, document, "approve").status_code == 200
    return document


def test_only_an_approved_document_becomes_an_example(client: Client, admin: Admin) -> None:
    document, _ = processed(client)
    assert code(add(client, document)) == (409, "INVALID_STATE")
    assert review(client, document, "approve").status_code == 200
    assert add(client, document, "reviewer").status_code == 403
    created = add(client, document)
    assert created.status_code == 201, created.text
    assert_matches_contract(created, COLLECTION["post"])
    assert code(add(client, document)) == (409, "INVALID_STATE")
    assert document in listed(client)
    row = admin.execute(
        "SELECT layout, answer FROM schema_example WHERE document_id = %s", [document]
    ).fetchone()
    assert row is not None
    assert row[1]["fields"]["total"]["value"] is not None
    assert row[1]["fields"]["total"]["raw_value"] in row[0]

    path = f"{PATH}/{created.json()['id']}"
    assert client.call("DELETE", path, client.session(A, "reviewer")).status_code == 403
    assert client.call("DELETE", path, client.session(A)).status_code == 204
    assert code(client.call("DELETE", path, client.session(A))) == (404, "NOT_FOUND")
    assert document not in listed(client)


def test_examples_stay_in_the_tenant(client: Client) -> None:
    document = approved(client)
    created = add(client, document).json()
    other = client.session(B)
    assert code(client.call("GET", PATH, other)) == (404, "NOT_FOUND")
    assert code(add(client, document, tenant=B)) == (404, "NOT_FOUND")
    own = f"/v1/schemas/{demo_id(B, 'schema', 'invoice', '1')}/examples"
    body = {"document_id": document}
    assert code(client.call("POST", own, other, body)) == (404, "NOT_FOUND")
    path = f"{PATH}/{created['id']}"
    assert code(client.call("DELETE", path, other)) == (404, "NOT_FOUND")
    assert document in listed(client)


def test_document_of_another_schema_is_refused(client: Client) -> None:
    document = approved(client)
    unknown = f"/v1/schemas/{uuid4()}/examples"
    body = {"document_id": document}
    assert code(client.call("POST", unknown, client.session(A), body)) == (404, "NOT_FOUND")


def test_example_outlives_the_retention_period(client: Client, admin: Admin) -> None:
    """TEC-101: süre örnekken dolmaz; örnek kaldırılınca belgenin kendi tarihi geri gelir."""
    session = client.session(A)
    document, plain = approved(client), approved(client)
    path = f"/v1/documents/{document}"
    before = client.call("GET", path, session).json()["expires_at"]
    example = f"{PATH}/{add(client, document).json()['id']}"
    shown = client.call("GET", path, session)
    assert_matches_contract(shown, PATHS["/v1/documents/{document_id}"]["get"])
    assert shown.json()["expires_at"] is None
    assert client.call("DELETE", example, session).status_code == 204
    assert client.call("GET", path, session).json()["expires_at"] == before

    example = f"{PATH}/{add(client, document).json()['id']}"
    admin.execute(
        "UPDATE schema_example SET document_expires_at = now() WHERE document_id = %s", [document]
    )
    admin.execute("UPDATE document SET expires_at = now() WHERE id = %s", [plain])

    def purged(name: str) -> bool:
        row = admin.execute("SELECT purged_at FROM document WHERE id = %s", [name]).fetchone()
        return row is not None and row[0] is not None

    # Temizlikçi aynı turda örnek olmayanı siler, örneğe dokunmaz.
    eventually(lambda: purged(plain))
    assert not purged(document)
    assert client.call("GET", path, session).status_code == 200
    assert document in listed(client)

    assert client.call("DELETE", example, session).status_code == 204
    assert code(client.call("GET", path, session)) == (410, "DOCUMENT_GONE")
    eventually(lambda: purged(document))


def test_example_goes_with_its_document(client: Client, admin: Admin) -> None:
    document = approved(client)
    assert add(client, document).status_code == 201
    deleted = client.call("DELETE", f"/v1/documents/{document}", client.session(A))
    assert deleted.status_code == 202
    assert document not in listed(client)
    eventually(
        lambda: (
            admin.execute(
                "SELECT FROM schema_example WHERE document_id = %s", [document]
            ).fetchone()
            is None
        )
    )
