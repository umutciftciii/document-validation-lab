"""Webhook hedefleri ve olayların yazılması."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest

from .client import PDF, SPEC, A, B, Client, assert_matches_contract, code, readable_pdf
from .conftest import Stack, eventually
from .test_processing import Admin, finished, upload
from .test_reviews import review

pytestmark = pytest.mark.stack

EVENTS = SPEC["components"]["schemas"]["WebhookEventType"]["enum"]
OPEN_JOBS = (
    "SELECT count(*) FROM processing_job j JOIN outbox_event o ON o.payload->>'job_id' = j.id::text"
    " WHERE j.status IN ('queued', 'running')"
)
URL = "https://alici.invalid/olay?belirtec=gizli"


@pytest.fixture(scope="module", autouse=True)
def no_sender(stack: Stack) -> Iterator[None]:
    """Burada kayda bakılır; gönderim test_webhook_delivery.py'dedir."""
    stack.compose("stop", "webhooks")
    yield
    stack.compose("start", "webhooks")


@pytest.fixture(autouse=True)
def clean(admin: Admin) -> Iterator[None]:
    """Ortam öteki test dosyalarıyla ortaktır: onların hedefi ve süren işi sonucu değiştirmesin."""
    eventually(lambda: admin.execute(OPEN_JOBS).fetchone() == (0,))
    admin.execute("DELETE FROM webhook_endpoint")
    admin.execute("DELETE FROM webhook_event")
    yield
    admin.execute("DELETE FROM webhook_endpoint")
    admin.execute("DELETE FROM webhook_event")


def create(
    client: Client, tenant: str = A, events: list[str] | None = None, url: str = URL
) -> dict[str, Any]:
    body = {"url": url, "subscribed_events": events or EVENTS}
    response = client.call("POST", "/v1/webhooks", client.session(tenant), body)
    assert response.status_code == 201, response.text
    assert_matches_contract(response, SPEC["paths"]["/v1/webhooks"]["post"])
    created: dict[str, Any] = response.json()
    return created


def deliveries(client: Client, webhook: str, tenant: str = A) -> list[dict[str, Any]]:
    path = f"/v1/webhooks/{webhook}/deliveries"
    response = client.call("GET", path, client.session(tenant))
    assert_matches_contract(response, SPEC["paths"]["/v1/webhooks/{webhook_id}/deliveries"]["get"])
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def test_secret_is_shown_once_and_stored_sealed(client: Client, admin: Admin) -> None:
    created = create(client)
    secret, webhook = created["secret"], created["webhook"]
    assert secret.startswith("whsec_")
    listed = client.call("GET", "/v1/webhooks", client.session(A))
    assert listed.json()["items"] == [webhook]
    row = admin.execute("SELECT secret_ciphertext FROM webhook_endpoint").fetchone()
    assert row is not None
    assert secret.encode() not in row[0]
    audit = admin.execute(
        "SELECT action, metadata::text FROM audit_event WHERE object_id = %s", [webhook["id"]]
    ).fetchall()
    assert [action for action, _ in audit] == ["webhook.created"]
    assert "gizli" not in audit[0][1]


@pytest.mark.parametrize(
    "change",
    [
        {"url": "http://alici.invalid/"},
        {"url": "https://127.0.0.1/"},
        {"url": "https://alici.invalid:5432/"},
        {"subscribed_events": []},
        {"subscribed_events": ["document.processed"]},
        {"subscribed_events": [EVENTS[0], EVENTS[0]]},
        {"secret": "benim"},
    ],
)
def test_bad_target_is_refused(client: Client, change: dict[str, Any]) -> None:
    body = {"url": URL, "subscribed_events": EVENTS} | change
    response = client.call("POST", "/v1/webhooks", client.session(A), body)
    assert code(response) == (422, "VALIDATION_FAILED")


def test_endpoint_count_is_limited(client: Client) -> None:
    body = {"url": URL, "subscribed_events": EVENTS}
    headers = client.session(A)
    with ThreadPoolExecutor(4) as pool:
        codes = list(
            pool.map(
                lambda _: client.http.post("/v1/webhooks", headers=headers, json=body).status_code,
                range(12),
            )
        )
    assert sorted(codes) == [201] * 10 + [409] * 2
    create(client, B)


def test_each_decision_is_recorded_for_its_subscribers(client: Client, admin: Admin) -> None:
    everything = create(client)["webhook"]["id"]
    only_approved = create(client, events=["document.approved"])["webhook"]["id"]
    other = create(client, B)["webhook"]["id"]

    approved = upload(client, readable_pdf())
    finished(client, approved)
    total = {"path": "total", "value": "1.00"}
    assert review(client, approved, "save", changes=[total]).status_code == 200
    assert review(client, approved, "approve", 2).status_code == 200
    rejected = upload(client, readable_pdf(2))
    finished(client, rejected)
    assert review(client, rejected, "reject", reason="deneme").status_code == 200
    failed = upload(client, PDF)
    assert finished(client, failed)["status"] == "failed"

    items = deliveries(client, everything)
    assert [item["event_type"] for item in reversed(items)] == [
        "document.needs_review",
        "document.approved",
        "document.needs_review",
        "document.rejected",
        "document.failed",
    ]
    assert all(
        (item["attempt"], item["status"], item["http_status"]) == (1, "pending", None)
        for item in items
    )
    assert [item["event_id"] for item in deliveries(client, only_approved)] == [
        items[3]["event_id"]
    ]
    assert deliveries(client, other, B) == []
    rows = admin.execute("SELECT document_id::text FROM webhook_event ORDER BY created_at")
    assert [row[0] for row in rows] == [approved, approved, rejected, rejected, failed]


def test_nothing_is_recorded_without_a_subscriber(client: Client, admin: Admin) -> None:
    create(client, events=["document.failed"])
    finished(client, upload(client, readable_pdf()))
    assert admin.execute("SELECT count(*) FROM webhook_event").fetchone() == (0,)


def test_refused_decision_records_nothing(client: Client) -> None:
    document = upload(client, readable_pdf())
    finished(client, document)
    webhook = create(client)["webhook"]["id"]
    assert review(client, document, "approve", 7).status_code == 409
    assert deliveries(client, webhook) == []


def test_deleting_removes_deliveries(client: Client, admin: Admin) -> None:
    webhook = create(client)["webhook"]["id"]
    finished(client, upload(client, readable_pdf()))
    assert len(deliveries(client, webhook)) == 1
    path, headers = f"/v1/webhooks/{webhook}", client.session(A)
    assert client.call("DELETE", path, headers).status_code == 204
    assert admin.execute("SELECT count(*) FROM webhook_delivery").fetchone() == (0,)
    for method, target in (("DELETE", path), ("GET", f"{path}/deliveries")):
        assert code(client.call(method, target, headers)) == (404, "NOT_FOUND")


def test_api_key_needs_scope(client: Client) -> None:
    _, headers = client.api_key(A, scopes=["webhooks:manage"])
    assert client.call("GET", "/v1/webhooks", headers).status_code == 200
    _, headers = client.api_key(A, scopes=["documents:read"])
    assert code(client.call("GET", "/v1/webhooks", headers)) == (403, "FORBIDDEN")
    missing = client.call("DELETE", f"/v1/webhooks/{uuid4()}", client.session(A))
    assert code(missing) == (404, "NOT_FOUND")
