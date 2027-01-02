"""İşleme: yüklemeden sonuca, kayıp mesaj, ölen worker, kesinti (T04, T09, T17)."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from random import Random
from typing import Any
from uuid import UUID, uuid4

import httpx2
import psycopg
import pytest
import redis
from docflow_contracts.types import DocumentText
from docflow_core.queue import NAMESPACE, make_broker, send
from docflow_core.seed import demo_id
from docflow_validation.basic import BasicValidator
from docflow_worker import jobs
from docflow_worker.dispatcher import ACTOR
from docflow_worker.layers.extraction.mock import MockExtractor
from PIL import Image

from tests.exam.ubl import invoice_xml
from tests.ocr_benchmark.score import was_read
from tests.samples.generate import MIME, Sample, generate
from tests.samples.invoices import Scenario, make_invoice
from tests.samples.others import make_waybill

from .client import CONTRACTS, PDF, SPEC, A, B, Client, assert_matches_contract, code
from .client import readable_pdf as pdf
from .conftest import Stack, eventually

pytestmark = pytest.mark.stack

type Admin = psycopg.Connection[Any]


GOOD = pdf(2)
VERSIONS = {
    "ocr": "mock-1",
    "classifier": "mock-1",
    "extractor": "mock-1",
    "validator": "rules-4",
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


def test_upload_is_traced_to_the_worker(client: Client, stack: Stack, admin: Admin) -> None:
    """Destek, yanıttaki istek kimliğinden işin bütün kayıtlarına ulaşır."""
    response = client.upload(client.session(A), GOOD)
    request, document = response.headers["X-Request-Id"], response.json()["document_id"]
    finished(client, document)
    entries = [
        json.loads(line)
        for line in stack.compose("logs", "--no-log-prefix", "api", "worker").splitlines()
        if request in line
    ]
    by_service = {entry["service"]: entry for entry in entries}
    assert set(by_service) == {"api", "worker"}
    assert by_service["api"]["tenant_id"] == str(demo_id(A))
    done = by_service["worker"]
    assert (done["message"], done["document_id"]) == ("iş tamamlandı", document)
    assert done["waited_ms"] >= 0
    stages = {"preprocessing", "ocr", "classifying", "extracting", "validating"}
    assert set(done["stage_ms"]) == stages
    row = admin.execute(
        "SELECT stage_ms, extract(epoch FROM finished_at - started_at) * 1000"
        " FROM processing_job WHERE document_id = %s",
        [document],
    ).fetchone()
    assert row is not None
    assert row[0] == done["stage_ms"]
    assert 0 < sum(row[0].values()) <= row[1] + 50


def test_failed_stage_is_timed(client: Client, admin: Admin) -> None:
    document = upload(client, GOOD[:300])
    finished(client, document)
    row = admin.execute(
        "SELECT stage_ms FROM processing_job WHERE document_id = %s", [document]
    ).fetchone()
    assert row is not None
    assert set(row[0]) == {"preprocessing"}


@pytest.mark.parametrize(
    ("name", "marked", "checked"),
    [
        ("01-klasik-sade", False, True),
        ("04-klasik-karekod-farkli", True, True),
        ("03-klasik-iskonto", False, False),
    ],
)
def test_qr_code_is_compared(
    client: Client, admin: Admin, name: str, marked: bool, checked: bool
) -> None:
    sample = next(sample for sample in generate() if sample.name == name)
    document = upload(client, sample.content)
    finished(client, document)
    reasons, raw = extraction(admin, document)
    assert ("QR_MISMATCH" in reasons) is marked
    assert ("QR_MISMATCH" not in raw["unchecked_rules"]) is checked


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
    assert reasons == [
        "REVIEW_REQUIRED_BY_POLICY",
        "REQUIRED_FIELD_MISSING",
        "MOCK_EXTRACTOR",
        "DOCUMENT_TYPE_UNCERTAIN",
    ]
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


def e_invoice() -> tuple[dict[str, Any], bytes]:
    rng = Random(7)  # noqa: S311
    invoice = make_invoice(rng, Scenario("tevkifat", lines=2, withholding="5/10"), "tr")
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + invoice_xml(rng, invoice)
    assert invoice.issue_date is not None
    return {
        "supplier_name": invoice.supplier_name,
        "supplier_tax_id": invoice.supplier_tax_id,
        "invoice_number": invoice.number,
        "issue_date": invoice.issue_date.isoformat(),
        "currency": "TRY",
        "subtotal": str(invoice.subtotal),
        "tax_total": str(invoice.tax_total),
        "total": str(invoice.total),
        "withholding_total": str(invoice.withholding),
        "payable_total": str(invoice.payable),
    }, xml.encode()


def test_e_invoice_xml_is_read_without_a_model(client: Client, admin: Admin) -> None:
    """Değerler dosyadandır: mock çıkarıcı bilmediği belgede hepsini boş bırakırdı."""
    expected_fields, content = e_invoice()
    document = upload(client, content, "text/xml")
    body = finished(client, document)
    assert (body["status"], body["document_type"]) == ("needs_review", "invoice")
    assert (body["mime_type"], body["page_count"]) == ("application/xml", None)
    response = get(client, document, "result")
    assert_matches_contract(response, SPEC["paths"]["/v1/documents/{document_id}/result"]["get"])
    result = response.json()
    assert {name: cell["value"] for name, cell in result["fields"].items()} == expected_fields
    assert {cell["evidence"]["source"] for cell in result["fields"].values()} == {"structured"}
    assert len(result["tables"]["line_items"]) == 2
    assert result["reasons"] == ["REVIEW_REQUIRED_BY_POLICY"]
    row = job_row(admin, document)
    assert row["versions"] == {
        "ocr": "none",
        "classifier": "ubl-tr-1",
        "extractor": "ubl-tr-1",
        "validator": "rules-4",
    }
    assert set(row["stage_ms"]) == {"preprocessing", "extracting", "validating"}
    used = admin.execute(
        "SELECT pages, ocr_backend FROM usage_event WHERE document_id = %s", [document]
    ).fetchone()
    assert used == (0, "none")
    # Başka çalışma alanı XML'in de sonucunu göremez; sayfa görüntüsü yoktur.
    other = client.call("GET", f"/v1/documents/{document}/result", client.session(B))
    assert code(other) == (404, "NOT_FOUND")
    assert get(client, document, "pages/1").status_code == 409


def test_xml_that_is_not_an_invoice(client: Client, admin: Admin) -> None:
    _, content = e_invoice()
    waybill = content.replace(b"xsd:Invoice-2", b"xsd:DespatchAdvice-2")
    document = upload(client, waybill, "application/xml")
    assert finished(client, document)["document_type"] == "other"
    assert extraction(admin, document)[0] == [
        "REVIEW_REQUIRED_BY_POLICY",
        "UNSUPPORTED_DOCUMENT_TYPE",
    ]
    for bad, reason in (
        (b"<?xml version='1.0'?><html/>", "DOCUMENT_UNSUPPORTED"),
        (b"<?xml version='1.0'?><!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>", "DOCUMENT_REJECTED"),
    ):
        document = upload(client, bad, "application/xml")
        body = finished(client, document)
        assert (body["status"], body["latest_job"]["error_code"]) == ("failed", reason)


def test_our_own_number_as_supplier_is_marked(client: Client, admin: Admin) -> None:
    """Ayar yalnızca kendi çalışma alanını ve sonra işlenen belgeyi etkiler."""
    sample = next(s for s in generate() if s.name == "01-klasik-sade")
    number = sample.fields["supplier_tax_id"].value

    def use(tenant: str, numbers: list[Any]) -> None:
        path, headers = "/v1/tenant/settings", client.session(tenant)
        body = {"tax_ids": numbers, "retention_days": 30}
        assert client.call("PUT", path, headers, body).status_code == 200

    def reasons() -> list[str]:
        document = upload(client, sample.content, MIME[sample.format])
        finished(client, document)
        found: list[str] = extraction(admin, document)[0]
        return found

    use(A, [])
    use(B, [number])
    try:
        assert "OWN_TAX_ID_AS_SUPPLIER" not in reasons()
        use(A, [number])
        assert "OWN_TAX_ID_AS_SUPPLIER" in reasons()
    finally:
        use(A, [])
        use(B, [])
    rows = admin.execute(
        "SELECT metadata FROM audit_event WHERE action = 'tenant.settings_updated'"
        " AND tenant_id = %s ORDER BY created_at DESC LIMIT 2",
        [demo_id(A)],
    ).fetchall()
    assert rows == [({"tax_ids": count, "retention_days": 30},) for count in (0, 1)]


# --- Sonuç ve sayfa uçları ---


def get(client: Client, document: str, path: str) -> httpx2.Response:
    return client.call("GET", f"/v1/documents/{document}/{path}", client.session(A))


def flat(result: dict[str, Any]) -> dict[str, Any]:
    cells = dict(result["fields"])
    for table, rows in result["tables"].items():
        for index, row in enumerate(rows):
            cells |= {f"{table}[{index}].{name}": cell for name, cell in row.items()}
    return cells


def test_result_shows_what_was_stored(client: Client, admin: Admin) -> None:
    samples = sorted(generate(), key=lambda s: (s.pages, len(s.rows)))
    sample = samples[-1]  # çok sayfalı ve en çok kalemli
    assert len(sample.rows) > 10  # satır 10, satır 2'den sonra gelmeli
    mime_type = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}[sample.format]
    document = upload(client, sample.content, mime_type)
    finished(client, document)
    response = get(client, document, "result")
    assert_matches_contract(response, SPEC["paths"]["/v1/documents/{document_id}/result"]["get"])
    body = response.json()
    cells = flat(body)
    assert {
        path: (
            cell["value"],
            cell["missing_reason"],
            cell["raw_value"],
            cell["evidence"] and cell["evidence"]["page"],
        )
        for path, cell in cells.items()
    } == expected(sample)
    schema = json.loads((CONTRACTS / "schemas/invoice.v1.json").read_text(encoding="utf-8"))
    assert list(body["fields"]) == [field["name"] for field in schema["fields"]]
    located = [c["evidence"]["bbox"] for c in cells.values() if c["evidence"]]
    assert located
    assert all(x0 < x1 and y0 < y1 for x0, y0, x1, y1 in located)
    assert (body["job_id"], body["versions"]) == (str(job_row(admin, document)["id"]), VERSIONS)
    assert (body["status"], body["verified"], body["revision"]) == ("needs_review", False, 1)
    columns = {
        table["name"]: [{"name": c["name"], "value_type": c["type"]} for c in table["columns"]]
        for table in schema["tables"]
    }
    assert body["schema"] == {"name": "invoice", "version": 1, "columns": columns}


def test_unsupported_type_has_no_fields(client: Client) -> None:
    document = upload(client, make_waybill()[0])
    finished(client, document)
    response = get(client, document, "result")
    assert_matches_contract(response, SPEC["paths"]["/v1/documents/{document_id}/result"]["get"])
    body = response.json()
    assert (body["document_type"], body["fields"], body["tables"]) == ("other", {}, {})


def test_latest_revision_is_returned(client: Client, admin: Admin) -> None:
    document = upload(client)
    finished(client, document)
    admin.execute(
        "INSERT INTO extraction (tenant_id, document_id, job_id, schema_version_id, revision,"
        " status, verified_at) SELECT tenant_id, document_id, job_id, schema_version_id, 2,"
        " 'approved', now() FROM extraction WHERE document_id = %s",
        [document],
    )
    body = get(client, document, "result").json()
    assert (body["revision"], body["status"], body["verified"]) == (2, "approved", True)


def test_pages_are_png_and_deterministic(client: Client) -> None:
    document = upload(client, pdf(2))
    finished(client, document)
    first, second = (get(client, document, f"pages/{page}") for page in (1, 2))
    for response in (first, second):
        assert response.status_code == 200
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        with Image.open(io.BytesIO(response.content), formats=["PNG"]) as image:
            assert max(image.size) == 1600
    for page in ("0", "3", "11", "-1", "x", "1.png"):
        assert code(get(client, document, f"pages/{page}")) == (404, "NOT_FOUND"), page


def test_results_before_and_without_success(client: Client, stack: Stack, admin: Admin) -> None:
    failed = upload(client, PDF)
    finished(client, failed)
    stack.compose("stop", "worker")
    try:
        waiting = upload(client)
        for document in (failed, waiting):
            for path in ("result", "pages/1"):
                assert code(get(client, document, path)) == (409, "RESULT_NOT_READY")
    finally:
        stack.compose("start", "worker")
    finished(client, waiting)
    for document, change in ((waiting, "deleted_at"), (failed, "expires_at")):
        admin.execute(f"UPDATE document SET {change} = now() WHERE id = %s", [document])  # noqa: S608
        for path in ("result", "pages/1"):
            assert code(get(client, document, path)) == (410, "DOCUMENT_GONE")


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
        empty = MockExtractor().extract(DocumentText(pages=[]), schema)
        result = BasicValidator().validate(empty, schema)
        outcome = jobs.Outcome(2, "invoice", schema_id, result, [], VERSIONS)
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


READ = """
import json, sys
from pathlib import Path
from tempfile import TemporaryFile
from docflow_contracts.layers import SourceFile
from docflow_core.settings import get_settings
from docflow_worker.backends import OCR

settings = get_settings()
with TemporaryFile() as file:
    file.write(sys.stdin.buffer.read())
    file.seek(0)
    source = SourceFile(file, sys.argv[1], b"", int(sys.argv[2]))
    print(OCR["local"](settings).read(source).model_dump_json())
"""


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("11-sikisik-cok-sayfali", "text_layer"),
        ("18-english-cok-sayfali", "ocr"),
        ("09-bantli-tevkifat", "ocr"),
        ("05-klasik-cok-oranli", "ocr"),
    ],
)
def test_documents_are_read_in_the_image(stack: Stack, name: str, source: str) -> None:
    """T02'nin OCR kısmı: imajdaki model, root olmayan kullanıcı ve konteyner bellek sınırı."""
    sample = next(sample for sample in generate() if sample.name == name)
    command = ["exec", "-T", "worker", "python", "-c", READ, MIME[sample.format], str(sample.pages)]
    text = DocumentText.model_validate_json(stack.compose(*command, stdin=sample.content))
    assert [(page.number, page.source) for page in text.pages] == [
        (number, source) for number in range(1, sample.pages + 1)
    ]
    cells = [*sample.fields.values(), *(cell for row in sample.rows for cell in row.values())]
    read = [was_read(cell, text) for cell in cells if cell.raw is not None]
    # Yapay bozulmuş fotoğrafta tek harf yanlış okunabilir (docs/09).
    assert sum(read) >= 0.97 * len(read)
