"""İşleme: yüklemeden sonuca, kayıp mesaj, ölen worker, kesinti (T04, T09, T17)."""

from __future__ import annotations

import io
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import redis
from docflow_contracts.types import DocumentText
from docflow_core.queue import NAMESPACE, make_broker, send
from docflow_core.seed import demo_id
from docflow_worker import jobs
from docflow_worker.dispatcher import ACTOR
from docflow_worker.layers.extraction.mock import MockExtractor
from docflow_worker.layers.validation.basic import BasicValidator
from reportlab.pdfgen.canvas import Canvas

from tests.samples.generate import Sample, generate
from tests.samples.others import make_waybill

from .client import PDF, A, Client
from .conftest import Stack, eventually

pytestmark = pytest.mark.stack

type Admin = psycopg.Connection[Any]


def pdf(pages: int = 1, **options: Any) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, **options)
    for _ in range(pages):
        canvas.drawString(72, 72, "sentetik")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


GOOD = pdf(2)
VERSIONS = {
    "ocr": "mock-1",
    "classifier": "mock-1",
    "extractor": "mock-1",
    "validator": "basic-1",
}


@pytest.fixture
def app(stack: Stack) -> Iterator[jobs.Connection]:
    url = stack.settings.database_url.get_secret_value()
    with psycopg.connect(url, autocommit=True) as connection:
        yield connection


def upload(client: Client, content: bytes = GOOD, mime_type: str = "application/pdf") -> str:
    response = client.upload(client.session(A), content, mime_type=mime_type)
    assert response.status_code == 202, response.text
    identifier: str = response.json()["document_id"]
    return identifier


def show(client: Client, document: str) -> dict[str, Any]:
    body: dict[str, Any] = client.call("GET", f"/v1/documents/{document}", client.session(A)).json()
    return body


def finished(client: Client, document: str, timeout: float = 45) -> dict[str, Any]:
    eventually(lambda: show(client, document)["status"] in {"needs_review", "failed"}, timeout, 0.2)
    return show(client, document)


def job_row(admin: Admin, document: str) -> dict[str, Any]:
    cursor = admin.execute("SELECT * FROM processing_job WHERE document_id = %s", [document])
    rows = cursor.fetchall()
    assert len(rows) == 1
    assert cursor.description is not None
    return dict(zip([column.name for column in cursor.description], rows[0], strict=True))


def stored(admin: Admin, document: str) -> dict[str, tuple[Any, ...]]:
    rows = admin.execute(
        "SELECT f.path, f.value, f.missing_reason, f.raw_value, f.page"
        " FROM extracted_field f JOIN extraction e ON e.id = f.extraction_id"
        " WHERE e.document_id = %s",
        [document],
    ).fetchall()
    return {row[0]: row[1:] for row in rows}


def expected(sample: Sample) -> dict[str, tuple[Any, ...]]:
    cells = dict(sample.fields)
    for index, row in enumerate(sample.rows):
        cells |= {f"line_items[{index}].{name}": cell for name, cell in row.items()}
    return {
        path: (c.value, c.missing_reason, *((None, None) if c.value is None else (c.raw, c.page)))
        for path, c in cells.items()
    }


def extraction(admin: Admin, document: str) -> tuple[list[str], dict[str, Any]]:
    rows = admin.execute(
        "SELECT reasons, raw_output FROM extraction WHERE document_id = %s", [document]
    ).fetchall()
    assert len(rows) == 1
    reasons, raw = rows[0]
    return reasons, raw


def age_dispatch(admin: Admin, job_id: UUID) -> None:
    """Yeniden gönderim aralığını bekletmeden geçmiş sayar."""
    admin.execute(
        "UPDATE outbox_event SET dispatched_at = now() - interval '2 hours'"
        " WHERE payload->>'job_id' = %s AND dispatched_at IS NOT NULL",
        [str(job_id)],
    )


def dispatched(admin: Admin, document: str) -> bool:
    row = admin.execute(
        "SELECT dispatched_at IS NOT NULL FROM outbox_event o JOIN processing_job j"
        " ON o.payload->>'job_id' = j.id::text WHERE j.document_id = %s",
        [document],
    ).fetchone()
    return row is not None and row[0]


# --- Sonuç ---


def test_samples_are_processed(client: Client, admin: Admin) -> None:
    mime_types = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}
    # Her biçim ve görüntü kalitesinden en az bir örnek, çok sayfalılar dahil.
    chosen = {(s.format, s.quality, s.pages > 1): s for s in generate()}.values()
    uploaded = [(s, upload(client, s.content, mime_types[s.format])) for s in chosen]
    for sample, document in uploaded:
        body = finished(client, document)
        assert (body["status"], body["page_count"]) == ("needs_review", sample.pages), sample.name
        assert (body["revision"], body["document_type"]) == (1, "invoice")
        job = body["latest_job"]
        assert (job["status"], job["stage"], job["error_code"]) == ("succeeded", None, None)
        assert job["started_at"] <= job["finished_at"]
        row = job_row(admin, document)
        assert row["runs"] == 1
        assert row["versions"] == VERSIONS
        assert stored(admin, document) == expected(sample)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (PDF, "DOCUMENT_REJECTED"),
        (GOOD[:300], "DOCUMENT_REJECTED"),
        (pdf(encrypt="parola"), "DOCUMENT_ENCRYPTED"),
        (pdf(11), "PAGE_LIMIT_EXCEEDED"),
    ],
    ids=["bos", "kesik", "sifreli", "11-sayfa"],
)
def test_bad_document_fails_once(
    client: Client, admin: Admin, content: bytes, expected: str
) -> None:
    """T04'ün worker'da anlaşılan kısmı."""
    document = upload(client, content)
    body = finished(client, document)
    job = body["latest_job"]
    assert (body["status"], body["page_count"]) == ("failed", None)
    assert (job["status"], job["error_code"]) == ("failed", expected)
    assert job["stage"] == "preprocessing"
    assert job_row(admin, document)["runs"] == 1


def test_unknown_document_has_reasons_instead_of_values(client: Client, admin: Admin) -> None:
    """Tanınmayan belgede hiçbir değer uydurulmaz."""
    document = upload(client)
    body = finished(client, document)
    assert (body["status"], body["document_type"], body["revision"]) == (
        "needs_review",
        "invoice",
        1,
    )
    fields = stored(admin, document)
    assert len(fields) == 10
    assert set(fields.values()) == {(None, "extraction_failed", None, None)}
    reasons, raw = extraction(admin, document)
    assert reasons == ["REVIEW_REQUIRED_BY_POLICY", "REQUIRED_FIELD_MISSING", "MOCK_EXTRACTOR"]
    assert "TOTAL_MISMATCH" in raw["unchecked_rules"]
    usage = admin.execute(
        "SELECT pages, ocr_backend, extractor_backend FROM usage_event WHERE document_id = %s",
        [document],
    ).fetchall()
    assert usage == [(2, "mock-1", "mock-1")]


def test_other_document_type_is_not_extracted(client: Client, admin: Admin) -> None:
    """T03."""
    document = upload(client, make_waybill()[0])
    body = finished(client, document)
    assert (body["status"], body["document_type"]) == ("needs_review", "other")
    assert stored(admin, document) == {}
    assert extraction(admin, document)[0] == [
        "REVIEW_REQUIRED_BY_POLICY",
        "UNSUPPORTED_DOCUMENT_TYPE",
    ]


# --- Kayıp ve tekrar ---


def test_lost_queue_is_rebuilt_from_database(client: Client, stack: Stack, admin: Admin) -> None:
    """T17."""
    stack.compose("stop", "worker")
    document = upload(client)
    eventually(lambda: dispatched(admin, document))
    with redis.Redis.from_url(stack.settings.queue_url.get_secret_value()) as valkey:
        keys = valkey.keys(f"{NAMESPACE}*")
        assert keys
        valkey.delete(*keys)
    stack.up("worker")
    age_dispatch(admin, job_row(admin, document)["id"])
    assert finished(client, document)["status"] == "needs_review"


def test_job_waits_for_queue_outage(client: Client, stack: Stack) -> None:
    stack.compose("stop", "valkey")
    try:
        document = upload(client)
    finally:
        stack.up("valkey")
    assert finished(client, document)["status"] == "needs_review"


def test_duplicate_messages_run_once(client: Client, stack: Stack, admin: Admin) -> None:
    stack.compose("stop", "worker")
    document = upload(client)
    job_id = job_row(admin, document)["id"]
    broker = make_broker(stack.settings)
    for _ in range(5):
        send(broker, ACTOR, demo_id(A), job_id)
    # Yanlış tenant ile gelen mesaj işi göremez.
    send(broker, ACTOR, uuid4(), job_id)
    broker.close()
    stack.up("worker")
    finished(client, document)
    last = upload(client)
    finished(client, last)  # kuyruktaki bütün kopyalar tüketildi
    assert job_row(admin, document)["runs"] == 1


def test_killed_worker_does_not_lose_the_job(client: Client, stack: Stack, admin: Admin) -> None:
    """T09. Depo dondurulur ki iş, worker öldüğünde gerçekten sürüyor olsun."""
    stack.compose("stop", "worker")
    document = upload(client)
    stack.compose("pause", "seaweedfs")
    try:
        stack.up("--no-deps", "worker")
        eventually(lambda: job_row(admin, document)["status"] == "running", 45, 0.1)
        assert show(client, document)["status"] == "processing"
        stack.kill("worker")
    finally:
        stack.compose("unpause", "seaweedfs")
        eventually(
            lambda: (
                {c["Health"] for c in stack.containers() if c["Service"] == "seaweedfs"}
                == {"healthy"}
            )
        )
    row = job_row(admin, document)
    assert (row["status"], row["runs"]) == ("running", 1)
    stack.up("worker")
    # Kilit süresi dolmadan kimse işi alamaz; süreyi bekletmeden geçiririz.
    admin.execute("UPDATE processing_job SET locked_until = now() WHERE id = %s", [row["id"]])
    age_dispatch(admin, row["id"])
    assert finished(client, document)["status"] == "needs_review"
    assert job_row(admin, document)["runs"] == 2


def test_document_that_kills_workers_is_given_up(
    client: Client, stack: Stack, admin: Admin
) -> None:
    stack.compose("stop", "worker")
    document = upload(client)
    eventually(lambda: dispatched(admin, document))
    job_id = job_row(admin, document)["id"]
    admin.execute(
        "UPDATE processing_job SET status = 'running', runs = %s, locked_until = now()"
        " WHERE id = %s",
        [jobs.MAX_RUNS, job_id],
    )
    stack.up("worker")
    age_dispatch(admin, job_id)
    body = finished(client, document)
    assert (body["status"], body["latest_job"]["error_code"]) == ("failed", "INTERNAL_ERROR")
    assert job_row(admin, document)["runs"] == jobs.MAX_RUNS


def test_storage_outage_is_retried_then_reported(
    client: Client, stack: Stack, admin: Admin
) -> None:
    stack.compose("stop", "worker")
    recovers, gives_up = upload(client), upload(client)
    eventually(lambda: dispatched(admin, gives_up))
    admin.execute(
        "UPDATE processing_job SET runs = %s WHERE document_id = %s",
        [jobs.MAX_RUNS - 1, gives_up],
    )
    stack.compose("stop", "seaweedfs")
    try:
        stack.up("--no-deps", "worker")
        failed = finished(client, gives_up, 90)
        eventually(lambda: job_row(admin, recovers)["runs"] >= 1, 60)
    finally:
        stack.up("seaweedfs")
    assert failed["latest_job"]["error_code"] == "SERVICE_UNAVAILABLE"
    eventually(lambda: job_row(admin, recovers)["status"] != "running")
    age_dispatch(admin, job_row(admin, recovers)["id"])
    assert finished(client, recovers)["status"] == "needs_review"


def test_deleted_document_is_not_processed(client: Client, stack: Stack, admin: Admin) -> None:
    stack.compose("stop", "worker")
    document = upload(client)
    admin.execute("UPDATE document SET deleted_at = now() WHERE id = %s", [document])
    stack.up("worker")
    eventually(lambda: job_row(admin, document)["status"] == "cancelled")
    assert job_row(admin, document)["runs"] == 0


# --- Kilit ---


def test_worker_without_lease_cannot_write(
    client: Client, stack: Stack, admin: Admin, app: jobs.Connection
) -> None:
    stack.compose("stop", "worker")
    try:
        document = upload(client)
        job_id = job_row(admin, document)["id"]
        first = jobs.claim(app, demo_id(A), job_id)
        assert first is not None
        assert jobs.claim(app, demo_id(A), job_id) is None  # kilit sürüyor
        admin.execute("UPDATE processing_job SET locked_until = now() WHERE id = %s", [job_id])
        second = jobs.claim(app, demo_id(A), job_id)
        assert second is not None
        assert second.run == 2
        schema_id, schema = jobs.load_schema(app, second)
        empty = MockExtractor().extract(DocumentText(source="ocr", pages=[]), schema)
        result = BasicValidator().validate(empty, schema)
        outcome = jobs.Outcome(2, "invoice", schema_id, result, VERSIONS)
        for write in (
            lambda: jobs.enter_stage(app, first, "ocr", 1),
            lambda: jobs.succeed(app, first, outcome),
            lambda: jobs.fail(app, first, "INTERNAL_ERROR"),
            lambda: jobs.release(app, first, "INTERNAL_ERROR"),
        ):
            with pytest.raises(jobs.LostLease):
                write()
        assert job_row(admin, document)["status"] == "running"
        jobs.succeed(app, second, outcome)
        assert show(client, document)["status"] == "needs_review"
        assert jobs.claim(app, demo_id(A), job_id) is None  # biten iş yeniden başlamaz
    finally:
        stack.up("worker")


def test_dispatcher_has_no_document_credentials(stack: Stack) -> None:
    names = stack.compose(
        "exec", "-T", "dispatcher", "python", "-c", "import os; print(*sorted(os.environ))"
    ).split()
    assert {n for n in names if n.startswith("DOCFLOW_")} == {
        "DOCFLOW_DISPATCHER_DATABASE_URL",
        "DOCFLOW_QUEUE_URL",
        "DOCFLOW_LOG_LEVEL",
    }


def test_files_are_opened_within_limits_in_the_image(stack: Stack) -> None:
    """Süreç sayısı ve bellek sınırı, imajın root olmayan kullanıcısıyla."""
    source = (
        "import os\n"
        "from docflow_worker.inspect_file import limit_resources\n"
        "limit_resources()\n"
        "for f in (os.fork, lambda: bytearray(2 * 1024**3)):\n"
        "    try:\n"
        "        f(); print('ok')\n"
        "    except (MemoryError, OSError) as e:\n"
        "        print(type(e).__name__)\n"
    )
    output = stack.compose("exec", "-T", "worker", "python", "-c", source)
    assert output.split() == ["BlockingIOError", "MemoryError"]
