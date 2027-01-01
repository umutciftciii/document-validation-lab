"""Düzeltme, onay ve ret (T07, T08, T16): API'den veritabanına."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest

from tests.samples.generate import generate

from .client import SPEC, A, B, Client, assert_matches_contract, code
from .test_processing import Admin, finished, upload

pytestmark = pytest.mark.stack

SAMPLES = {sample.name: sample for sample in generate()}
GOOD = "03-klasik-iskonto"
REVIEW = SPEC["paths"]["/v1/reviews/{document_id}"]["patch"]
CHANGES = SPEC["paths"]["/v1/reviews/{document_id}/changes"]["get"]


def processed(client: Client, name: str = GOOD) -> tuple[str, dict[str, Any]]:
    document = upload(client, SAMPLES[name].content)
    finished(client, document)
    return document, result(client, document)


def result(client: Client, document: str) -> dict[str, Any]:
    body: dict[str, Any] = client.call(
        "GET", f"/v1/documents/{document}/result", client.session(A)
    ).json()
    return body


def review(
    client: Client,
    document: str,
    action: str,
    revision: int = 1,
    role: str = "reviewer",
    **more: Any,
) -> Any:
    body = {"action": action, "expected_revision": revision, **more}
    response = client.call("PATCH", f"/v1/reviews/{document}", client.session(A, role), body)
    if response.status_code == 200:
        assert_matches_contract(response, REVIEW)
    return response


def change(path: str, value: object) -> dict[str, object]:
    missing = {"missing_reason": "illegible"} if value is None else {}
    return {"path": path, "value": value, **missing}


def history(client: Client, document: str) -> list[dict[str, Any]]:
    response = client.call("GET", f"/v1/reviews/{document}/changes", client.session(A))
    assert_matches_contract(response, CHANGES)
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def audits(admin: Admin, document: str) -> list[tuple[str, dict[str, int]]]:
    return admin.execute(
        "SELECT action, metadata FROM audit_event WHERE object_id = %s AND action <> %s"
        " ORDER BY created_at",
        [document, "document.created"],
    ).fetchall()


def test_correction_opens_a_revision_and_reruns_the_rules(client: Client, admin: Admin) -> None:
    """T08: bozulan toplam işaretlenir, düzeltilince işaret kalkar; ilk revizyon değişmez."""
    document, before = processed(client)
    total = before["fields"]["total"]["value"]
    response = review(client, document, "save", changes=[change("total", "1.00")], reason="deneme")
    assert response.status_code == 200, response.text
    wrong = response.json()
    assert (wrong["revision"], wrong["status"], wrong["verified"]) == (2, "needs_review", False)
    assert wrong["fields"]["total"]["evidence"]["source"] == "manual"
    assert "TOTAL_MISMATCH" in wrong["fields"]["total"]["validation"]["codes"]
    assert {"TOTAL_MISMATCH", "MOCK_EXTRACTOR"} <= {*wrong["reasons"]}
    assert wrong["tables"] == before["tables"]

    right = review(client, document, "save", 2, changes=[change("total", total)]).json()
    assert right["revision"] == 3
    assert right["reasons"] == before["reasons"]
    assert result(client, document) == right
    row = client.call("GET", f"/v1/documents/{document}", client.session(A)).json()
    assert (row["status"], row["revision"]) == ("needs_review", 3)

    first = admin.execute(
        "SELECT f.value, f.evidence_source FROM extracted_field f JOIN extraction e"
        " ON e.id = f.extraction_id WHERE e.document_id = %s AND e.revision = 1"
        " AND f.path = 'total'",
        [document],
    ).fetchall()
    assert first == [(total, before["fields"]["total"]["evidence"]["source"])]
    seen = [
        (h["revision"], h["path"], h["old_value"], h["new_value"])
        for h in history(client, document)
    ]
    assert seen == [(3, "total", "1.00", total), (2, "total", total, "1.00")]
    assert audits(admin, document) == [
        ("document.corrected", {"revision": 2, "changes": 1}),
        ("document.corrected", {"revision": 3, "changes": 1}),
    ]


def test_missing_field_is_filled_and_approved(client: Client, admin: Admin) -> None:
    """T07."""
    document, before = processed(client, "12-sikisik-fatura-no-yok")
    assert "REQUIRED_FIELD_MISSING" in before["reasons"]
    approved = review(
        client, document, "approve", changes=[change("invoice_number", "ORN1")], reason="ek sayfada"
    ).json()
    assert (approved["status"], approved["verified"], approved["revision"]) == ("approved", True, 2)
    assert approved["decision_reason"] == "ek sayfada"
    assert approved["verified_at"] is not None
    assert "REQUIRED_FIELD_MISSING" not in approved["reasons"]
    row = admin.execute(
        "SELECT d.status, e.status, u.email FROM document d JOIN extraction e"
        " ON e.document_id = d.id AND e.revision = 2 JOIN user_account u ON u.id = e.verified_by"
        " WHERE d.id = %s",
        [document],
    ).fetchone()
    assert row == ("approved", "approved", "reviewer@demo-a.example")
    assert audits(admin, document) == [("document.approved", {"revision": 2, "changes": 1})]
    assert code(review(client, document, "reject", 2, reason="x")) == (409, "INVALID_STATE")


def test_decision_alone_opens_no_revision(client: Client) -> None:
    document, before = processed(client)
    same = change("total", before["fields"]["total"]["value"])
    assert review(client, document, "save", changes=[same]).json() == before
    rejected = review(client, document, "reject", reason="bize ait değil").json()
    assert (rejected["status"], rejected["revision"]) == ("rejected", 1)
    assert (rejected["verified"], rejected["verified_at"]) == (False, None)
    assert rejected["decision_reason"] == "bize ait değil"
    assert history(client, document) == []


def test_rows_are_added_and_removed(client: Client) -> None:
    document, before = processed(client)
    rows = before["tables"]["line_items"]
    after = review(
        client,
        document,
        "save",
        changes=[change(f"line_items[{len(rows)}].line_total", "5.00")],
        removed_rows=["line_items[0]"],
    ).json()["tables"]["line_items"]
    assert after[:-1] == rows[1:]
    assert after[-1]["line_total"]["value"] == "5.00"
    assert after[-1]["description"]["missing_reason"] == "not_found"
    removed = [h for h in history(client, document) if h["path"].startswith("line_items[0]")]
    assert removed
    assert all(h["new_value"] is None for h in removed)


def test_qr_code_is_compared_again(client: Client) -> None:
    document, before = processed(client, "01-klasik-sade")
    assert "QR_MISMATCH" not in before["reasons"]
    after = review(client, document, "save", changes=[change("invoice_number", "ORN1")]).json()
    assert after["fields"]["invoice_number"]["validation"]["codes"] == ["QR_MISMATCH"]


def test_stale_revision_changes_nothing(client: Client) -> None:
    """T16: eşzamanlı iki istekten yalnızca biri yazılır."""
    document, _ = processed(client)

    def write(value: str) -> tuple[int, Any]:
        response = other[value].call(
            "PATCH",
            f"/v1/reviews/{document}",
            headers,
            {"action": "save", "expected_revision": 1, "changes": [change("total", value)]},
        )
        return response.status_code, response.json()

    headers = client.session(A)
    other = {value: Client(client.stack) for value in ("1.00", "2.00", "3.00", "4.00")}
    with ThreadPoolExecutor(len(other)) as pool:
        answers = list(pool.map(write, other))
    for extra in other.values():
        extra.http.close()
    assert sorted(status for status, _ in answers) == [200, 409, 409, 409]
    for status, body in answers:
        if status == 409:
            assert (body["code"], body["details"]) == ("REVISION_CONFLICT", {"revision": 2})
    assert len(history(client, document)) == 1


def test_wrong_requests_change_nothing(client: Client) -> None:
    document, before = processed(client)
    for changes in (
        [change("total", "1.00"), change("total", "2.00")],
        [change("supplier_name", "a"), change("total", "1,00")],
        [change("iban", "x")],
        [change("supplier_name", "a\x00b")],
    ):
        response = review(client, document, "save", changes=changes)
        assert code(response) == (422, "VALIDATION_FAILED")
    assert result(client, document) == before


def test_unsupported_document_can_only_be_rejected(client: Client) -> None:
    from tests.samples.others import make_waybill

    document = upload(client, make_waybill()[0])
    finished(client, document)
    assert code(review(client, document, "approve")) == (409, "INVALID_STATE")
    assert review(client, document, "reject", reason="irsaliye").json()["status"] == "rejected"


def confirm_type(client: Client, document: str, revision: int = 1) -> Any:
    path = f"/v1/reviews/{document}/confirm-type"
    headers = client.session(A, "reviewer")
    return client.call("POST", path, headers, {"expected_revision": revision})


def test_reviewer_can_have_a_rejected_type_processed(client: Client, admin: Admin) -> None:
    from tests.samples.others import make_waybill

    document = upload(client, make_waybill()[0])
    first = finished(client, document)
    assert code(confirm_type(client, document, 2)) == (409, "REVISION_CONFLICT")
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: confirm_type(client, document), range(4)))
    assert sorted(answer.status_code for answer in answers) == [202, 409, 409, 409]
    after = finished(client, document)
    assert (after["document_type"], after["revision"]) == ("invoice", 2)
    assert after["latest_job"]["attempt"] == 2
    assert after["latest_job"]["id"] != first["latest_job"]["id"]
    body = result(client, document)
    assert "UNSUPPORTED_DOCUMENT_TYPE" not in body["reasons"]
    assert "DOCUMENT_TYPE_UNCERTAIN" not in body["reasons"]
    assert list(body["fields"])
    assert audits(admin, document) == [("document.type_confirmed", {"revision": 1})]
    assert code(confirm_type(client, document, 2)) == (409, "INVALID_STATE")


def test_confirmed_type_survives_a_failure(client: Client, admin: Admin) -> None:
    """Kişinin kararı, işleme yarıda kalıp yeniden denense de geçerlidir."""
    from tests.samples.others import make_waybill

    document = upload(client, make_waybill()[0])
    finished(client, document)
    retry = f"/v1/documents/{document}/retry"
    assert code(client.call("POST", retry, client.session(A))) == (409, "INVALID_STATE")
    admin.execute(
        "UPDATE processing_job SET type_confirmed = true WHERE document_id = %s", [document]
    )
    admin.execute("UPDATE document SET status = 'failed' WHERE id = %s", [document])
    assert client.call("POST", retry, client.session(A)).status_code == 202
    assert finished(client, document)["document_type"] == "invoice"
    assert audits(admin, document) == [("document.retried", {})]


def test_attempts_are_limited(client: Client, admin: Admin) -> None:
    document = upload(client, b"%PDF-1.7\n%%EOF\n")
    finished(client, document)
    admin.execute("UPDATE processing_job SET attempt = 10 WHERE document_id = %s", [document])
    response = client.call("POST", f"/v1/documents/{document}/retry", client.session(A))
    assert code(response) == (409, "INVALID_STATE")


def test_document_without_a_result_cannot_be_reviewed(client: Client) -> None:
    document = upload(client, b"%PDF-1.7\n%%EOF\n")
    finished(client, document)
    assert code(review(client, document, "approve")) == (409, "RESULT_NOT_READY")


def test_api_key_decision_names_the_key(client: Client, admin: Admin) -> None:
    document, _ = processed(client)
    key_id, headers = client.api_key(A, scopes=["reviews:write"])
    body = {"action": "approve", "expected_revision": 1, "changes": [change("total", "1.00")]}
    response = client.call("PATCH", f"/v1/reviews/{document}", headers, body)
    assert response.json()["status"] == "approved"
    assert {(h["actor_type"], h["actor_id"]) for h in history(client, document)} == {
        ("api_key", key_id)
    }
    row = admin.execute(
        "SELECT verified_by, created_by FROM extraction WHERE document_id = %s AND revision = 2",
        [document],
    ).fetchone()
    assert row == (None, None)


def test_history_stays_in_the_tenant(client: Client) -> None:
    document, _ = processed(client)
    review(client, document, "save", changes=[change("total", "1.00")])
    path = f"/v1/reviews/{document}"
    body = {"action": "approve", "expected_revision": 2}
    assert code(client.call("PATCH", path, client.session(B), body)) == (404, "NOT_FOUND")
    assert code(client.call("GET", f"{path}/changes", client.session(B))) == (404, "NOT_FOUND")
    missing = client.call("PATCH", f"/v1/reviews/{uuid4()}", client.session(A), body)
    assert code(missing) == (404, "NOT_FOUND")
    assert result(client, document)["status"] == "needs_review"
