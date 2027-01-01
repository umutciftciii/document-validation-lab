"""Silme ve saklama süresi (T12): erişim hemen kapanır, içerik geride kalmaz."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from docflow_core.seed import demo_id
from docflow_core.storage import make_client

from tests.samples.generate import generate

from .client import SPEC, A, B, Client, assert_matches_contract, code
from .conftest import Stack, eventually
from .test_processing import Admin, finished, upload

pytestmark = pytest.mark.stack

SAMPLE = next(generate())
DELETE = SPEC["paths"]["/v1/documents/{document_id}"]["delete"]


def delete(client: Client, document: str) -> Any:
    return client.call("DELETE", f"/v1/documents/{document}", client.session(A))


def objects(stack: Stack, document: str) -> list[str]:
    page = make_client(stack.settings).list_objects_v2(Bucket="docflow", Prefix=f"{demo_id(A)}/")
    return [item["Key"] for item in page.get("Contents", []) if document in item["Key"]]


def purged(admin: Admin, document: str) -> bool:
    row = admin.execute("SELECT purged_at FROM document WHERE id = %s", [document]).fetchone()
    return row is not None and row[0] is not None


def corrected(client: Client) -> str:
    """Her tabloda izi olan belge: sonuç, düzeltme, açıklama, webhook olayı."""
    document = upload(client, SAMPLE.content)
    finished(client, document)
    body = {
        "action": "save",
        "expected_revision": 1,
        "changes": [{"path": "supplier_name", "value": "Silinecek Kişi"}],
        "reason": "Silinecek açıklama",
    }
    path = f"/v1/reviews/{document}"
    assert client.call("PATCH", path, client.session(A), body).status_code == 200
    return document


def traces(admin: Admin, document: str) -> set[str]:
    """Belgenin kimliğini taşıyan satırların bulunduğu tablolar; yeni tablo da girer."""
    names = admin.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
    ).fetchall()
    return {
        name
        for (name,) in names
        if admin.execute(
            f"SELECT 1 FROM {name} t WHERE to_jsonb(t)::text LIKE %s LIMIT 1",  # noqa: S608
            [f"%{document}%"],
        ).fetchone()
    }


@pytest.mark.parametrize("expires", [False, True], ids=["silinen", "süresi dolan"])
def test_nothing_is_left_behind(client: Client, stack: Stack, admin: Admin, expires: bool) -> None:
    hook = {"url": "https://alici.invalid/", "subscribed_events": ["document.needs_review"]}
    created = client.call("POST", "/v1/webhooks", client.session(A), hook).json()["webhook"]["id"]
    document = corrected(client)
    kept = corrected(client)
    assert len(objects(stack, document)) >= 2
    content = {"extraction", "review_change", "webhook_event", "idempotency_record"}
    assert content <= traces(admin, document)

    if expires:
        admin.execute("UPDATE document SET expires_at = now() WHERE id = %s", [document])
    else:
        response = delete(client, document)
        assert_matches_contract(response, DELETE)
    assert code(delete(client, document)) == (410, "DOCUMENT_GONE")
    eventually(lambda: purged(admin, document))

    assert objects(stack, document) == []
    assert traces(admin, document) == {"document", "processing_job", "usage_event", "audit_event"}
    row = admin.execute("SELECT to_jsonb(d) FROM document d WHERE id = %s", [document]).fetchone()
    assert row is not None
    assert SAMPLE.filename not in json.dumps(row[0])
    assert (row[0]["filename"], set(row[0]["sha256"][2:])) == ("", {"0"})
    dump = admin.execute(
        "SELECT (SELECT count(*) FROM extracted_field f LEFT JOIN extraction e"
        "  ON e.id = f.extraction_id WHERE e.id IS NULL)"
    ).fetchone()
    assert dump == (0,)
    actions = admin.execute(
        "SELECT action, actor_type FROM audit_event WHERE object_id = %s ORDER BY created_at",
        [document],
    ).fetchall()
    closing = ("document.expired", "system") if expires else ("document.deleted", "user")
    assert actions[-2:] == [closing, ("document.purged", "system")]

    assert code(client.call("GET", f"/v1/documents/{document}", client.session(A))) == (
        410,
        "DOCUMENT_GONE",
    )
    assert code(client.call("DELETE", f"/v1/documents/{document}", client.session(B))) == (
        404,
        "NOT_FOUND",
    )
    result = client.call("GET", f"/v1/documents/{kept}/result", client.session(A))
    assert result.status_code == 200  # öteki belgeye dokunulmaz
    assert objects(stack, kept)
    client.call("DELETE", f"/v1/webhooks/{created}", client.session(A))


def test_cleaner_waits_for_the_running_worker(client: Client, stack: Stack, admin: Admin) -> None:
    """Worker kilidi sürerken sayfa yazabilir; dosyalar kilit dolunca silinir."""
    stack.compose("stop", "worker")
    try:
        document = upload(client, SAMPLE.content)
        admin.execute(
            "UPDATE processing_job SET status = 'running', runs = 1,"
            " locked_until = now() + interval '1 hour' WHERE document_id = %s",
            [document],
        )
        assert delete(client, document).status_code == 202
        status = "SELECT status FROM processing_job WHERE document_id = %s"
        assert admin.execute(status, [document]).fetchone() == ("cancelled",)
        time.sleep(7)  # temizlikçinin bir turundan uzun
        assert not purged(admin, document)
        assert objects(stack, document)
        admin.execute(
            "UPDATE processing_job SET locked_until = now() WHERE document_id = %s", [document]
        )
        eventually(lambda: purged(admin, document))
        assert objects(stack, document) == []
    finally:
        stack.up("worker")


def test_deletion_survives_a_storage_outage(client: Client, stack: Stack, admin: Admin) -> None:
    document = upload(client, SAMPLE.content)
    finished(client, document)
    stack.compose("stop", "seaweedfs")
    try:
        assert delete(client, document).status_code == 202
        time.sleep(7)
        assert not purged(admin, document)  # dosya silinmeden silindi denmez
    finally:
        stack.up("seaweedfs")
    eventually(lambda: purged(admin, document), 90)
    assert objects(stack, document) == []
