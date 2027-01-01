"""Silme ve saklama süresi (T12): erişim hemen kapanır, içerik geride kalmaz."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from docflow_core.seed import demo_id
from docflow_core.storage import ObjectStore, make_client
from docflow_worker import leftovers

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


# --- Artıklar ---


def restart_cleaner(stack: Stack) -> None:
    """Denetim açılışta ve saatte bir yapılır."""
    stack.compose("restart", "cleaner")
    stack.up("--no-deps", "cleaner")


def test_orphaned_files_are_removed(client: Client, stack: Stack, admin: Admin) -> None:
    """Yeni yüklenen ve kaydı olan dosyaya dokunulmaz."""
    store = ObjectStore(stack.settings)
    tenant = demo_id(A)
    kept, purged_one, unknown, fresh = upload(client), upload(client), uuid4(), uuid4()
    finished(client, purged_one)
    assert delete(client, purged_one).status_code == 202
    eventually(lambda: purged(admin, purged_one))
    for document in (purged_one, unknown, fresh):  # silmeden sonra yazan worker, ölen API
        store.put(f"{tenant}/{document}/original", BytesIO(b"x"), "application/pdf")

    class Aged(ObjectStore):
        def walk(self, prefix: str) -> Iterator[tuple[str, datetime]]:
            for key, modified in super().walk(prefix):
                yield key, modified if str(fresh) in key else modified - timedelta(hours=2)

    with psycopg.connect(
        stack.database_url("docflow_dispatcher", "DOCFLOW_DISPATCHER_PASSWORD"), autocommit=True
    ) as finder:
        assert leftovers.remove_orphans(finder, Aged(stack.settings)) >= 2
    assert objects(stack, str(unknown)) == objects(stack, purged_one) == []
    assert objects(stack, str(fresh))
    assert objects(stack, kept)
    store.delete_prefix(f"{tenant}/{fresh}/")


def test_expired_records_are_removed(client: Client, stack: Stack, admin: Admin) -> None:
    old, recent = (upload(client, SAMPLE.content) for _ in range(2))
    for document in (old, recent):
        finished(client, document)
    event = (
        "SELECT o.id FROM outbox_event o JOIN processing_job j ON o.payload->>'job_id' = j.id::text"
        " WHERE j.document_id = %s"
    )
    admin.execute(
        "UPDATE idempotency_record SET expires_at = now() WHERE response_body->>'document_id' = %s",
        [old],
    )
    admin.execute(
        "UPDATE outbox_event SET dispatched_at = now() - interval '8 days'"  # noqa: S608
        f" WHERE id = ({event})",
        [old],
    )
    client.new_session(A, "viewer")
    admin.execute(
        "UPDATE session SET expires_at = now() WHERE id ="
        " (SELECT id FROM session ORDER BY created_at DESC LIMIT 1)"
    )
    restart_cleaner(stack)
    eventually(lambda: admin.execute(event, [old]).fetchone() is None)
    assert admin.execute(event, [recent]).fetchone() is not None
    assert "idempotency_record" not in traces(admin, old)
    assert "idempotency_record" in traces(admin, recent)
    left = admin.execute("SELECT count(*) FROM session WHERE expires_at <= now()").fetchone()
    assert left == (0,)


def test_deleted_file_leaves_the_disk(client: Client, stack: Stack, admin: Admin) -> None:
    """Depo, silinen nesneyi sıkıştırmaya kadar diskte tutar; sıkıştırma saatte bir çalışır."""
    marker = f"%{uuid4().hex}".encode()
    document = upload(client, SAMPLE.content + b"\n" + marker)
    finished(client, document)

    def on_disk() -> bool:
        script = f"grep -rlaF '{marker.decode()}' /data || true"
        return bool(stack.compose("exec", "-T", "seaweedfs", "sh", "-c", script).strip())

    assert on_disk()
    assert delete(client, document).status_code == 202
    eventually(lambda: purged(admin, document))
    sweep = "http://127.0.0.1:9333/vol/vacuum?garbageThreshold=0.0001"

    def gone() -> bool:
        # Depo, silinen nesnenin parçalarını arka planda bırakır; erken sıkıştırma onları bulmaz.
        stack.compose("exec", "-T", "seaweedfs", "wget", "-q", "-O", "/dev/null", sweep)
        return not on_disk()

    eventually(gone, 90, 3)


def test_restored_backup_does_not_revive_deleted_documents(
    client: Client, stack: Stack, admin: Admin
) -> None:
    document = upload(client, SAMPLE.content)
    kept = upload(client, SAMPLE.content)
    for name in (document, kept):
        finished(client, name)
    dump = ("exec", "-T", "postgres", "sh", "-c")
    stack.compose(*dump, "pg_dump -U postgres -Fc docflow > /tmp/yedek")
    store = ObjectStore(stack.settings)
    original = BytesIO()
    key = f"{demo_id(A)}/{document}/original"
    store.download(key, original)
    assert delete(client, document).status_code == 202
    eventually(lambda: purged(admin, document))

    services = ("api", "worker", "dispatcher", "cleaner", "webhooks")
    stack.compose("stop", *services)
    try:
        restore = "pg_restore -U postgres --clean --if-exists -d docflow /tmp/yedek"
        stack.compose(*dump, restore)
        original.seek(0)
        store.put(key, original, "application/pdf")
        assert not purged(admin, document)  # belge yedekle geri geldi
        stack.compose(
            "run", "--rm", "--no-deps", "cleaner",
            "python", "-m", "docflow_worker.cleaner", "--after-restore",
        )  # fmt: skip
    finally:
        stack.up()
    assert code(client.call("GET", f"/v1/documents/{document}", client.session(A))) == (
        410,
        "DOCUMENT_GONE",
    )
    eventually(lambda: purged(admin, document))
    assert objects(stack, document) == []
    path = f"/v1/documents/{kept}/result"
    assert client.call("GET", path, client.session(A)).status_code == 200
