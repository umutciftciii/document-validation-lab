"""Belge yükleme, liste ve durum (T04, T05). Nesne deposu ile veritabanı birlikte denetlenir."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import httpx2
import psycopg
import pytest
from docflow_core.seed import demo_id
from docflow_core.storage import make_client

from tests.samples.generate import generate

from .client import PDF, SPEC, A, B, Client, assert_matches_contract, code
from .conftest import Stack

pytestmark = pytest.mark.stack

LIMIT = 15 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)
JPEG = b"\xff\xd8\xff\xe0" + bytes(32)
type Admin = psycopg.Connection[Any]


@pytest.fixture(scope="module")
def s3(stack: Stack) -> Any:
    return make_client(stack.settings)


@pytest.fixture(scope="module", autouse=True)
def nothing_is_processed(stack: Stack) -> Iterator[None]:
    """Yükleme tek başına sınanır; işleme test_processing.py'dedir."""
    stack.compose("stop", "worker", "dispatcher", "cleaner")
    yield
    stack.up()


def object_keys(s3: Any) -> set[str]:
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket="docflow")
    return {item["Key"] for page in pages for item in page.get("Contents", [])}


def state(s3: Any, admin: Admin) -> tuple[set[str], list[Any]]:
    """Reddedilen istekten sonra değişmemesi gereken her şey."""
    counts = [
        admin.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
        for table in ("document", "processing_job", "outbox_event", "idempotency_record")
    ]
    return object_keys(s3), counts


def test_upload_is_stored_with_its_job(client: Client, admin: Admin, s3: Any) -> None:
    sample = next(generate())
    response = client.upload(
        client.session(A), sample.content, filename="C:\\belgeler\\Şubat \u202efatura.pdf"
    )
    assert response.status_code == 202
    assert "Idempotent-Replayed" not in response.headers
    accepted = response.json()
    row = admin.execute(
        "SELECT d.object_key, d.sha256, d.tenant_id, d.expires_at - d.created_at, j.id, o.payload,"
        "  o.dispatched_at, a.metadata"
        " FROM document d JOIN processing_job j ON j.document_id = d.id"
        " JOIN outbox_event o ON o.payload->>'job_id' = j.id::text"
        " JOIN audit_event a ON a.object_id = d.id WHERE d.id = %s",
        [accepted["document_id"]],
    ).fetchall()
    assert len(row) == 1
    key, sha256, tenant_id, retention, job_id, payload, dispatched_at, metadata = row[0]
    assert key == f"{tenant_id}/{accepted['document_id']}/original"
    assert tenant_id == demo_id(A)
    assert sha256 == hashlib.sha256(sample.content).digest()
    assert retention.days == 30
    assert str(job_id) == accepted["job_id"] == payload["job_id"]
    assert payload.keys() == {"job_id"}
    assert dispatched_at is None
    assert metadata == {"mime_type": "application/pdf", "byte_size": len(sample.content)}
    stored = s3.get_object(Bucket="docflow", Key=key)
    assert stored["Body"].read() == sample.content
    assert stored["ContentType"] == "application/pdf"

    document = client.call("GET", f"/v1/documents/{accepted['document_id']}", client.session(A))
    assert_matches_contract(document, SPEC["paths"]["/v1/documents/{document_id}"]["get"])
    body = document.json()
    assert body["filename"] == "Şubat fatura.pdf"
    assert (body["status"], body["page_count"], body["revision"]) == ("queued", None, None)
    assert (body["latest_job"]["id"], body["latest_job"]["status"]) == (str(job_id), "queued")


@pytest.mark.parametrize(
    ("content", "mime_type", "stored"),
    [
        (PNG, "image/png", "image/png"),
        (JPEG, "image/jpg", "image/jpeg"),
        (JPEG, "application/octet-stream", "image/jpeg"),
    ],
)
def test_type_comes_from_content(
    client: Client, content: bytes, mime_type: str, stored: str
) -> None:
    response = client.upload(client.session(A), content, mime_type=mime_type)
    path = f"/v1/documents/{response.json()['document_id']}"
    assert client.call("GET", path, client.session(A)).json()["mime_type"] == stored


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"content": b""}, (422, "VALIDATION_FAILED")),
        ({"content": b"merhaba"}, (422, "DOCUMENT_UNSUPPORTED")),
        ({"content": b"<html>%PDF-1.7"}, (422, "DOCUMENT_UNSUPPORTED")),
        ({"content": b"PK\x03\x04" + bytes(64)}, (422, "DOCUMENT_UNSUPPORTED")),
        ({"content": b"<Invoice/>", "mime_type": "text/xml"}, (422, "DOCUMENT_UNSUPPORTED")),
        ({"content": b"<?xml version='1.0'?><a/>"}, (422, "DOCUMENT_UNSUPPORTED")),  # beyan: PDF
        ({"content": PNG}, (422, "DOCUMENT_UNSUPPORTED")),  # beyan: application/pdf
        ({"mime_type": "text/html"}, (422, "DOCUMENT_UNSUPPORTED")),
        ({"content": PDF.ljust(LIMIT + 1, b" ")}, (413, "FILE_TOO_LARGE")),
        ({"content": PDF.ljust(2 * LIMIT, b" ")}, (413, "FILE_TOO_LARGE")),
        ({"data": {}}, (422, "VALIDATION_FAILED")),
        ({"data": {"flow_id": "x"}}, (422, "VALIDATION_FAILED")),
        ({"data": {"flow_id": str(uuid4())}}, (404, "NOT_FOUND")),
        ({"data": {"flow_id": str(demo_id(A, "flow")), "x": "1"}}, (422, "VALIDATION_FAILED")),
        ({"key": "kisa"}, (422, "VALIDATION_FAILED")),
        ({"key": "x" * 129}, (422, "VALIDATION_FAILED")),
    ],
)
def test_rejected_upload_leaves_nothing(
    client: Client, admin: Admin, s3: Any, change: dict[str, Any], expected: tuple[int, str]
) -> None:
    """T04."""
    before = state(s3, admin)
    assert code(client.upload(client.session(A), **change)) == expected
    assert state(s3, admin) == before


def test_file_at_the_limit_is_accepted(client: Client) -> None:
    response = client.upload(client.session(A), PDF.ljust(LIMIT, b" "))
    assert response.status_code == 202, response.text


def test_limit_does_not_trust_content_length(client: Client, admin: Admin, s3: Any) -> None:
    """Parçalı (chunked) gövdede uzunluk beyanı yoktur."""

    def body() -> Any:
        yield (
            b'--s\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n%PDF-"
        )
        for _ in range(17):
            yield bytes(1024 * 1024)
        yield b"\r\n--s--\r\n"

    before = state(s3, admin)
    client.http.cookies.clear()
    response = client.http.post(
        "/v1/documents",
        content=body(),
        headers={
            **client.session(A),
            "Idempotency-Key": str(uuid4()),
            "Content-Type": "multipart/form-data; boundary=s",
        },
    )
    assert code(response) == (413, "FILE_TOO_LARGE")
    assert state(s3, admin) == before


def test_large_upload_without_credentials(client: Client) -> None:
    """Gövde saklanmaz, ama istemci nedenini görür."""
    response = client.upload({"X-API-Key": "dfk_yok.yok"}, PDF.ljust(LIMIT, b" "))
    assert code(response) == (401, "UNAUTHENTICATED")


def test_other_endpoints_accept_small_bodies_only(client: Client) -> None:
    response = client.call("POST", "/v1/auth/login", body={"email": "a" * 70_000, "password": "x"})
    assert code(response) == (413, "FILE_TOO_LARGE")


def test_archived_flow_is_refused(client: Client, admin: Admin) -> None:
    flow = [demo_id(A, "flow")]
    admin.execute("UPDATE flow SET status = 'archived' WHERE id = %s", flow)
    try:
        assert code(client.upload(client.session(A))) == (409, "INVALID_STATE")
    finally:
        admin.execute("UPDATE flow SET status = 'active' WHERE id = %s", flow)


def test_shorter_flow_retention_wins(client: Client, admin: Admin) -> None:
    flow = demo_id(B, "flow")
    for days, expected in ((7, 7), (90, 30)):
        admin.execute("UPDATE flow SET retention_days = %s WHERE id = %s", [days, flow])
        try:
            document = client.document(B)
        finally:
            admin.execute("UPDATE flow SET retention_days = NULL WHERE id = %s", [flow])
        row = admin.execute(
            "SELECT expires_at - created_at FROM document WHERE id = %s", [document]
        ).fetchone()
        assert row is not None
        assert row[0].days == expected


# --- Idempotency (T05) ---


def test_same_key_and_content_replays(client: Client, admin: Admin, s3: Any) -> None:
    key = str(uuid4())
    first = client.upload(client.session(A), key=key)
    before = state(s3, admin)
    again = client.upload(client.session(A), key=key)
    assert (again.status_code, again.json()) == (202, first.json())
    assert again.headers["Idempotent-Replayed"] == "true"
    for change in (
        {"content": PDF + b"x"},
        {"filename": "baska.pdf"},
    ):
        response = client.upload(client.session(A), key=key, **change)
        assert code(response) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert state(s3, admin) == before


def test_key_belongs_to_tenant_and_expires(client: Client, admin: Admin) -> None:
    key = str(uuid4())
    first = client.upload(client.session(A), key=key).json()
    other = client.upload(client.session(B), tenant=B, key=key)
    assert other.status_code == 202
    assert "Idempotent-Replayed" not in other.headers
    assert other.json()["document_id"] != first["document_id"]
    admin.execute("UPDATE idempotency_record SET expires_at = now() WHERE key = %s", [key])
    late = client.upload(client.session(A), key=key)
    assert late.status_code == 202
    assert late.json()["document_id"] != first["document_id"]


def test_concurrent_requests_open_one_job(
    client: Client, stack: Stack, admin: Admin, s3: Any
) -> None:
    key, headers = str(uuid4()), client.session(A)
    objects, (documents, *_) = state(s3, admin)

    def send(_: int) -> httpx2.Response:
        own = Client(stack)
        try:
            return own.upload(headers, PDF.ljust(1024 * 1024, b" "), key=key)
        finally:
            own.http.close()

    with ThreadPoolExecutor(8) as executor:
        responses = list(executor.map(send, range(8)))
    assert {r.status_code for r in responses} == {202}
    assert len({r.json()["job_id"] for r in responses}) == 1
    assert sum("Idempotent-Replayed" not in r.headers for r in responses) == 1
    after, (count, *_) = state(s3, admin)
    assert count[0] == documents[0] + 1
    assert len(after - objects) == 1


# --- Liste ve durum ---


def test_list_filters(client: Client, admin: Admin) -> None:
    headers = client.session(B)
    ids = [client.document(B) for _ in range(3)]
    admin.execute("UPDATE document SET status = 'needs_review' WHERE id = %s", [ids[0]])
    admin.execute("UPDATE document SET status = 'failed' WHERE id = %s", [ids[1]])

    def listed(query: str) -> list[str]:
        response = client.call("GET", f"/v1/documents?limit=100&{query}", headers)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert listed("")[:3] == ids[::-1]
    assert listed("status=needs_review")[:1] == [ids[0]]
    assert listed("status=needs_review&status=failed")[:2] == [ids[1], ids[0]]
    assert listed(f"flow_id={demo_id(B, 'flow')}") == listed("")
    # Başka tenant'ın Flow'u var olmayanla aynı görünür.
    assert listed(f"flow_id={demo_id(A, 'flow')}") == listed(f"flow_id={uuid4()}") == []
    page = client.call("GET", "/v1/documents?limit=2", headers).json()
    rest = client.call("GET", f"/v1/documents?limit=1&cursor={page['next_cursor']}", headers)
    assert [d["id"] for d in page["items"] + rest.json()["items"]] == ids[::-1]
    for query in ("status=yok", "flow_id=x"):
        response = client.call("GET", f"/v1/documents?{query}", headers)
        assert code(response) == (422, "VALIDATION_FAILED")


@pytest.mark.parametrize("change", ["deleted_at = now()", "expires_at = now()"])
def test_deleted_or_expired_document_is_gone(client: Client, admin: Admin, change: str) -> None:
    document = client.document(A)
    admin.execute(f"UPDATE document SET {change} WHERE id = %s", [document])  # noqa: S608
    path = f"/v1/documents/{document}"
    assert code(client.call("GET", path, client.session(A))) == (410, "DOCUMENT_GONE")
    # Silinmiş olduğu bilgisi de başka tenant'a sızmaz.
    assert code(client.call("GET", path, client.session(B))) == (404, "NOT_FOUND")
    listed = client.call("GET", "/v1/documents?limit=100", client.session(A)).json()["items"]
    assert document not in {item["id"] for item in listed}


def test_details_show_last_job_and_revision(client: Client, admin: Admin) -> None:
    document = client.document(A)
    job = uuid4()
    admin.execute(
        "INSERT INTO processing_job (id, tenant_id, document_id, attempt, status, stage)"
        " VALUES (%s, %s, %s, 2, 'running', 'ocr')",
        [job, demo_id(A), document],
    )
    schema = admin.execute(
        "SELECT active_schema_version_id FROM flow WHERE id = %s", [demo_id(A, "flow")]
    ).fetchone()
    assert schema is not None
    for revision in (1, 2):
        admin.execute(
            "INSERT INTO extraction (tenant_id, document_id, job_id, schema_version_id, revision,"
            " status) VALUES (%s, %s, %s, %s, %s, 'needs_review')",
            [demo_id(A), document, job, schema[0], revision],
        )
    body = client.call("GET", f"/v1/documents/{document}", client.session(A)).json()
    assert body["revision"] == 2
    assert UUID(body["latest_job"]["id"]) == job
    assert (body["latest_job"]["attempt"], body["latest_job"]["stage"]) == (2, "ocr")


# --- Sınır, log ve kesinti ---


def test_uploads_are_rate_limited_per_tenant(client: Client, admin: Admin, s3: Any) -> None:
    key = str(uuid4())
    replayed = client.upload(client.session(B), tenant=B, key=key)
    admin.execute(
        "INSERT INTO document (tenant_id, flow_id, filename, mime_type, byte_size, sha256,"
        " object_key, expires_at) SELECT %s, %s, 'sinir', 'application/pdf', 1,"
        " sha256('x'), 'sinir/' || n, now() + interval '1 day' FROM generate_series(1, 120) n",
        [demo_id(B), demo_id(B, "flow")],
    )
    try:
        before = state(s3, admin)
        response = client.upload(client.session(B), tenant=B)
        assert code(response) == (429, "RATE_LIMITED")
        assert int(response.headers["Retry-After"]) >= 1
        assert state(s3, admin) == before
        assert client.upload(client.session(A)).status_code == 202
        again = client.upload(client.session(B), tenant=B, key=key)
        assert again.json() == replayed.json()
    finally:
        admin.execute("DELETE FROM document WHERE filename = 'sinir'")


def test_logs_have_no_document_details(client: Client, stack: Stack) -> None:
    key = f"anahtar-{uuid4()}"
    client.upload(client.session(A), PDF + b"gizli-icerik", key=key, filename="gizli-ad.pdf")
    client.upload(client.session(A), b"gizli-icerik", filename="gizli-ad.pdf")
    time.sleep(1)
    logs = stack.compose("logs", "api")
    assert '"/v1/documents"' in logs
    for secret in ("gizli-icerik", "gizli-ad", key):
        assert secret not in logs


def test_queue_outage_does_not_stop_uploads(client: Client, stack: Stack) -> None:
    headers = client.session(A)
    stack.compose("stop", "valkey")
    try:
        assert client.upload(headers).status_code == 202
    finally:
        stack.up("valkey")


def test_storage_outage_leaves_no_record(
    client: Client, stack: Stack, admin: Admin, s3: Any
) -> None:
    headers, key = client.session(A), str(uuid4())
    before = state(s3, admin)
    stack.compose("stop", "seaweedfs")
    try:
        assert code(client.upload(headers, key=key)) == (503, "SERVICE_UNAVAILABLE")
    finally:
        stack.up("seaweedfs")
    assert state(s3, admin) == before
    # Aynı anahtarla yeniden denemek güvenlidir.
    assert client.upload(headers, key=key).status_code == 202


def test_failed_transaction_removes_the_object(client: Client, admin: Admin, s3: Any) -> None:
    before = state(s3, admin)
    admin.execute(
        "ALTER TABLE outbox_event ADD CONSTRAINT bozuk CHECK (topic <> 'job.queued') NOT VALID"
    )
    try:
        assert code(client.upload(client.session(A))) == (500, "INTERNAL_ERROR")
    finally:
        admin.execute("ALTER TABLE outbox_event DROP CONSTRAINT bozuk")
    assert state(s3, admin) == before
