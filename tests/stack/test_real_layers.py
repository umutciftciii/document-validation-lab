"""Gerçek okuma ve çıkarım: yüklenen dosyadan API'deki JSON'a kadar hiçbir adım mock değildir."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from docflow_core.seed import demo_id

from tests.samples.generate import MIME, generate
from tests.samples.others import make_waybill

from .client import A, Client
from .conftest import Stack
from .test_flows import ORIGINAL, WAYBILL, named, publish
from .test_processing import Admin, extraction, finished, flat, get, job_row, upload

pytestmark = pytest.mark.stack

SAMPLES = {sample.name: sample for sample in generate()}
READY = 300  # saniye; model dört çekirdekte belge başına yaklaşık bir dakika çalışır
OPEN_MODEL = "import urllib.request as u; u.urlopen('http://model:8080/health', timeout=5)"
OPEN_INTERNET = "import socket; socket.create_connection(('1.1.1.1', 443), timeout=3)"


@pytest.fixture(scope="module", autouse=True)
def real_layers(stack: Stack) -> Iterator[None]:
    before = dict(stack.values)
    layers = ("OCR", "CLASSIFIER", "EXTRACTOR")
    stack.values |= {f"DOCFLOW_{layer}_BACKEND": "local" for layer in layers}
    stack.up("worker")
    yield
    stack.values = before
    stack.up("worker")


@pytest.mark.parametrize(
    "name",
    ["01-klasik-sade", "09-bantli-tevkifat", "17-english-talimat-enjeksiyonu"],
    ids=["T01 metin katmanı", "T02 fotoğraf", "T13 belgedeki talimat"],
)
def test_uploaded_file_becomes_correct_json(client: Client, admin: Admin, name: str) -> None:
    sample = SAMPLES[name]
    document = upload(client, sample.content, MIME[sample.format])
    body = finished(client, document, READY)
    assert body["status"] == "needs_review", body
    result = get(client, document, "result").json()
    assert "MOCK_EXTRACTOR" not in result["reasons"]
    assert "DOCUMENT_TYPE_UNCERTAIN" not in result["reasons"]
    assert not [version for version in result["versions"].values() if "mock" in str(version)]

    cells = flat(result)
    answers = {path: cell.value for path, cell in sample.fields.items()}
    for index, row in enumerate(sample.rows):
        answers |= {f"line_items[{index}].{column}": cell.value for column, cell in row.items()}
    kinds = {path: cell["value_type"] for path, cell in cells.items()}
    assert {path: plain(cell["value"], kinds[path]) for path, cell in cells.items()} == {
        path: plain(value, kinds[path]) for path, value in answers.items()
    }
    for path, cell in cells.items():
        if cell["value"] is None:
            continue
        evidence = cell["evidence"]
        assert evidence["excerpt"] == cell["raw_value"], path
        assert evidence["page"] == 1
        x0, y0, x1, y1 = evidence["bbox"]
        assert 0 <= x0 < x1 <= 1
        assert 0 <= y0 < y1 <= 1
    assert job_row(admin, document)["runs"] == 1
    reasons, raw = extraction(admin, document)
    assert "QR_MISMATCH" not in reasons
    assert ("QR_MISMATCH" in raw["unchecked_rules"]) is (sample.invoice.qr is None)


def test_document_that_only_mentions_an_invoice_is_not_extracted(
    client: Client, admin: Admin
) -> None:
    """T03: "fatura" sözcüğü geçen irsaliye fatura sayılmaz."""
    document = upload(client, make_waybill("Fatura No: SYN-2026-0001")[0])
    body = finished(client, document, READY)
    assert (body["status"], body["document_type"]) == ("needs_review", "other")
    assert extraction(admin, document)[0] == [
        "REVIEW_REQUIRED_BY_POLICY",
        "UNSUPPORTED_DOCUMENT_TYPE",
    ]
    path = f"/v1/reviews/{document}/confirm-type"
    response = client.call("POST", path, client.session(A), {"expected_revision": 1})
    assert response.status_code == 202
    body = finished(client, document, READY)  # kişi isterse yine de işlenir
    assert (body["status"], body["document_type"], body["revision"]) == (
        "needs_review",
        "invoice",
        2,
    )


def test_schema_added_later_reads_its_own_document_type(client: Client) -> None:
    """Faturaya özel kod olmadan: irsaliye şeması eklenir, irsaliye okunur ve örnek olur.

    Örnekten sonra eklenen alan boş kalmaz; örneğin bildiği alan örnekle okunur.
    """
    session = client.session(A)
    flow = f"/v1/flows/{demo_id(A, 'flow')}"
    first = named(WAYBILL)
    schema = publish(client, first)
    try:
        cells = read_waybill(client, flow, schema)
        assert cells["waybill_number"]["value"] == "SYN-IRS-0001"
        assert cells["shipped_at"]["value"] is None  # belgede tarih yok

        document = client.call("GET", "/v1/documents?limit=1", session).json()["items"][0]["id"]
        approval = {"action": "approve", "expected_revision": 1}
        review = client.call("PATCH", f"/v1/reviews/{document}", session, approval)
        assert review.status_code == 200, review.text
        taught = client.call(
            "POST", f"/v1/schemas/{schema}/examples", session, {"document_id": document}
        )
        assert taught.status_code == 201, taught.text
        added = {"name": "koli", "type": "decimal", "required": False, "description": "Koli"}
        second = first | {"version": 2, "fields": [*first["fields"], added]}
        cells = read_waybill(client, flow, publish(client, second), "Araç: 34 SYN 01")
        assert cells["waybill_number"]["value"] == "SYN-IRS-0001"
        assert float(cells["koli"]["value"]) == 12
    finally:
        back = {"active_schema_version_id": ORIGINAL}
        assert client.call("PATCH", flow, session, back).status_code == 200


def read_waybill(client: Client, flow: str, schema: str, *lines: str) -> dict[str, Any]:
    body = {"active_schema_version_id": schema}
    assert client.call("PATCH", flow, client.session(A), body).status_code == 200
    document = upload(client, make_waybill(*lines)[0])
    assert finished(client, document, READY)["document_type"] == "waybill"
    return flat(get(client, document, "result").json())


def plain(value: object, kind: str) -> object:
    """Sayının basılı sıfırları (`9227.90`) ve OCR'ın harf büyüklüğü (`A.ş.`) sonucu değiştirmez."""
    if value is None:
        return None
    return float(str(value)) if kind == "decimal" else str(value).casefold()


def test_model_is_reachable_only_from_the_worker(stack: Stack) -> None:
    stack.compose("exec", "-T", "worker", "python", "-c", OPEN_MODEL)
    for service, command in (("api", OPEN_MODEL), ("model", OPEN_INTERNET)):
        with pytest.raises(AssertionError, match=r"Error|error|timed out"):
            stack.compose("exec", "-T", service, "python", "-c", command)


def test_document_text_is_not_logged(stack: Stack) -> None:
    sample = SAMPLES["01-klasik-sade"]
    logs = stack.compose("logs", "worker", "model")
    for name in ("supplier_name", "supplier_tax_id", "invoice_number"):
        assert str(sample.fields[name].value) not in logs
