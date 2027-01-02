"""İmzalı teslimat (T09, T10): belge durumundan alıcının aldığı isteğe."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from docflow_core.queue import WEBHOOK_ACTOR, WEBHOOK_QUEUE, make_broker, send
from docflow_core.seed import demo_id
from jsonschema import Draft202012Validator, FormatChecker
from playwright.sync_api import Page, expect

from tests.certificates import write_certificate

from .client import SPEC, A, Client, assert_matches_contract, readable_pdf
from .conftest import PROJECT, ROOT, Stack, eventually
from .test_e2e import browser, page
from .test_processing import Admin, finished, upload
from .test_reviews import review
from .test_webhooks import clean, create, deliveries

pytestmark = pytest.mark.stack
# `clean` her testten önce ve sonra hedefleri siler; öbürleri oturum açmış tarayıcıdır.
__all__ = ["browser", "clean", "page"]

OK = "https://alici.test:8443/200"


@pytest.fixture(scope="module", autouse=True)
def receiver(stack: Stack, tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    folder = tmp_path_factory.mktemp("alici")
    write_certificate(folder, "alici.test", "ic-ag.test")
    stack.values |= {
        "RECEIVER_SCRIPT": str(Path(__file__).with_name("receiver.py")),
        "RECEIVER_CERTS": str(folder),
    }
    files = [*os.environ.get("COMPOSE_FILE", "compose.yaml").split(":")]
    options = [part for file in files for part in ("-f", file)]
    override = [*options, "-f", str(ROOT / "tests/stack/receiver.compose.yaml")]
    up = ("up", "--detach", "--wait", "--no-deps")
    stack.compose(*override, *up, "receiver", "webhooks")
    try:
        yield
    finally:
        stack.compose(*override, "rm", "--stop", "--force", "receiver")
        stack.compose(*options, *up, "webhooks")


def requests(event_id: str) -> list[dict[str, Any]]:
    command = ["docker", "exec", f"{PROJECT}-receiver-1", "cat", "/tmp/requests"]  # noqa: S108
    output = subprocess.check_output(command, text=True)  # noqa: S603
    found = [json.loads(line) for line in output.splitlines()]
    return [entry for entry in found if entry["headers"]["X-DocFlow-Event-Id"] == event_id]


def settled(client: Client, webhook: str, count: int = 1) -> list[dict[str, Any]]:
    """En az `count` deneme bitene kadar bekler; eskiden yeniye döner."""
    eventually(lambda: sum(d["status"] != "pending" for d in deliveries(client, webhook)) >= count)
    return deliveries(client, webhook)[::-1]


def test_signed_request_reaches_the_receiver(client: Client, stack: Stack) -> None:
    """Sprint 3 kapısı: belge incelemeye düşer, onaylanır; ikisi de imzalı bildirilir."""
    created = create(client, url=OK)
    document = upload(client, readable_pdf())
    finished(client, document)
    review(client, document, "save", changes=[{"path": "total", "value": "1.00"}])
    assert review(client, document, "approve", 2).status_code == 200
    items = settled(client, created["webhook"]["id"], 2)
    assert [(d["event_type"], d["attempt"], d["status"], d["http_status"]) for d in items] == [
        ("document.needs_review", 1, "delivered", 200),
        ("document.approved", 1, "delivered", 200),
    ]
    _, key = client.api_key(A, scopes=["results:read"])
    schema = SPEC["components"]["schemas"]["WebhookPayload"]
    validator = Draft202012Validator(
        {**schema, "components": SPEC["components"]}, format_checker=FormatChecker()
    )
    for item in items:
        (entry,) = requests(item["event_id"])
        headers, body = entry["headers"], json.loads(entry["body"])
        validator.validate(body)
        timestamp = headers["X-DocFlow-Timestamp"]
        assert abs(time.time() - int(timestamp)) < 60
        signed = f"{timestamp}.{entry['body']}".encode()
        expected = hmac.new(created["secret"].encode(), signed, hashlib.sha256).hexdigest()
        assert headers["X-DocFlow-Signature"] == f"v1={expected}"
        assert (body["document_id"], f"document.{body['status']}") == (document, item["event_type"])
        assert body["result_url"] == f"http://localhost:8000/v1/documents/{document}/result"
        path = body["result_url"].removeprefix("http://localhost:8000")
        assert client.call("GET", path, key).json()["status"] == "approved"


def signers(entry: dict[str, Any], *secrets: str) -> list[bool]:
    """Her anahtar için: alıcı bu isteği doğrulayabilir mi?"""
    headers = entry["headers"]
    signed = f"{headers['X-DocFlow-Timestamp']}.{entry['body']}".encode()
    found = headers["X-DocFlow-Signature"].split(",")
    return [
        f"v1={hmac.new(key.encode(), signed, hashlib.sha256).hexdigest()}" in found
        for key in secrets
    ]


def test_renewed_secret_overlaps_with_the_old_one(client: Client, admin: Admin) -> None:
    """TEC-106: geçişte iki anahtar, süre dolunca veya anahtar sızınca yalnızca yenisi imzalar."""
    created = create(client, url=OK)
    webhook, first = created["webhook"]["id"], created["secret"]

    def renew(keep: bool) -> dict[str, Any]:
        response = client.call(
            "POST",
            f"/v1/webhooks/{webhook}/secret",
            client.session(A, "developer"),
            {"keep_previous": keep},
        )
        assert response.status_code == 201
        assert_matches_contract(response, SPEC["paths"]["/v1/webhooks/{webhook_id}/secret"]["post"])
        renewed: dict[str, Any] = response.json()
        return renewed

    def last_request(count: int) -> dict[str, Any]:
        finished(client, upload(client, readable_pdf()))
        (entry,) = requests(settled(client, webhook, count)[-1]["event_id"])
        return entry

    second = renew(keep=True)
    assert second["webhook"]["previous_secret_expires_at"] is not None
    assert signers(last_request(1), first, second["secret"]) == [True, True]
    admin.execute("UPDATE webhook_endpoint SET previous_secret_expires_at = now()")
    (listed,) = client.call("GET", "/v1/webhooks", client.session(A)).json()["items"]
    assert listed["previous_secret_expires_at"] is None
    assert signers(last_request(2), first, second["secret"]) == [False, True]
    third = renew(keep=False)
    assert third["webhook"]["previous_secret_expires_at"] is None
    assert signers(last_request(3), second["secret"], third["secret"]) == [False, True]
    audit = admin.execute(
        "SELECT metadata FROM audit_event WHERE object_id = %s AND action = %s ORDER BY created_at",
        [webhook, "webhook.secret_rotated"],
    ).fetchall()
    assert audit == [({"keep_previous": True},), ({"keep_previous": False},)]


def test_target_is_managed_in_the_browser(client: Client, page: Page) -> None:
    missing = "https://alici.test:8443/404"
    page.get_by_role("link", name="Ayarlar").click()
    page.get_by_role("link", name="Webhook'lar").click()
    for url in (OK, missing):
        page.get_by_label("Adres", exact=True).fill(url)
        page.get_by_role("button", name="Hedef ekle").click()
        secret = page.get_by_label(f"İmza anahtarı: {url}").input_value()
        assert secret.startswith("whsec_")
    page.get_by_role("button", name=f"Anahtarı yenile: {OK}").click()
    page.get_by_role("button", name="Yeni anahtar üret").click()
    expect(page.get_by_text("anına kadar geçerli")).to_be_visible()
    document = upload(client, readable_pdf())
    finished(client, document)
    for target in client.call("GET", "/v1/webhooks", client.session(A)).json()["items"]:
        settled(client, target["id"])
    page.reload()
    assert secret not in page.content()
    for url, outcome, status in ((OK, "Ulaştı", 200), (missing, "Ulaşmadı, vazgeçildi", 404)):
        page.get_by_role("button", name=f"Teslimatlar: {url}").click()
        panel = page.get_by_role("region", name=f"Teslimatlar: {url}")
        expect(panel).to_contain_text(outcome)
        expect(panel).to_contain_text(f"Sunucunuzun yanıtı: {status}")
    page.get_by_role("button", name=f"Kaldır: {missing}").click()
    page.get_by_role("button", name="Hedefi kaldır").click()
    expect(page.get_by_text(f"Kaldırıldı: {missing}")).to_be_visible()
    expect(page.get_by_role("button", name=f"Teslimatlar: {missing}")).to_have_count(0)
    panel = page.get_by_role("button", name=f"Teslimatlar: {OK}")
    panel.click()
    page.get_by_role("link", name="İnceleme bekliyor").click()
    page.wait_for_url(f"**/belgeler/{document}")


def test_failing_receiver_is_retried_then_given_up(
    client: Client, stack: Stack, admin: Admin
) -> None:
    """T10: beş deneme, sonra `dead`. Bekleme süresi beklenmez, vade öne alınır."""
    webhook = create(client, url="https://alici.test:8443/503")["webhook"]["id"]
    document = upload(client, readable_pdf())
    finished(client, document)
    for attempt in range(1, 6):
        items = settled(client, webhook, attempt)
        assert (items[attempt - 1]["attempt"], items[attempt - 1]["http_status"]) == (attempt, 503)
        if attempt < 5:
            waiting = items[-1]
            assert (waiting["attempt"], waiting["status"]) == (attempt + 1, "pending")
            row = admin.execute(
                "UPDATE webhook_delivery d SET next_retry_at = now()"
                " FROM webhook_delivery o WHERE o.id = d.id AND d.id = %s"
                " RETURNING extract(epoch FROM o.next_retry_at - now())::float",
                [waiting["id"]],
            ).fetchone()
            assert row is not None
            base = 60 * 5 ** (attempt - 1)
            assert 0.8 * base - 30 < row[0] < 1.2 * base
    items = settled(client, webhook, 5)
    assert [d["status"] for d in items] == ["failed"] * 4 + ["dead"]
    assert len({d["event_id"] for d in items}) == 1
    bodies = [entry["body"] for entry in requests(items[0]["event_id"])]
    assert len(bodies) == 5
    assert len(set(bodies)) == 1
    # Alıcının hatası belgeyi etkilemez.
    assert finished(client, document)["status"] == "needs_review"


@pytest.mark.parametrize(
    ("url", "http_status", "error"),
    [
        ("https://alici.test:8443/404", 404, None),
        ("https://alici.test:8443/302", 302, None),
        ("https://ic-ag.test:8443/200", None, "address_not_allowed"),
        ("https://postgres:8443/200", None, "address_not_allowed"),
        ("https://localhost:8443/200", None, "address_not_allowed"),
    ],
)
def test_permanent_failure_is_not_retried(
    client: Client, stack: Stack, url: str, http_status: int | None, error: str | None
) -> None:
    webhook = create(client, url=url)["webhook"]["id"]
    finished(client, upload(client, readable_pdf()))
    (item,) = settled(client, webhook)
    assert (item["status"], item["http_status"], item["error"]) == ("dead", http_status, error)
    assert len(requests(item["event_id"])) == (http_status is not None)


def test_repeated_message_sends_once(client: Client, stack: Stack) -> None:
    """T09: kuyruk mesajı yinelenirse, hatta başka tenant adına gelirse istek yinelenmez."""
    webhook = create(client, url=OK)["webhook"]["id"]
    finished(client, upload(client, readable_pdf()))
    (item,) = settled(client, webhook)
    broker = make_broker(stack.settings, queue=WEBHOOK_QUEUE)
    for tenant in (A, A, "Demo B"):
        send(broker, WEBHOOK_ACTOR, demo_id(tenant), UUID(item["id"]), queue=WEBHOOK_QUEUE)
    broker.close()
    # Ardından gönderilen olay ulaştığında öncekiler de işlenmiştir.
    finished(client, upload(client, readable_pdf()))
    settled(client, webhook, 2)
    assert len(requests(item["event_id"])) == 1


def test_delivery_waits_while_the_sender_is_down(client: Client, stack: Stack) -> None:
    webhook = create(client, url=OK)["webhook"]["id"]
    stack.compose("kill", "--signal", "SIGKILL", "webhooks")
    try:
        finished(client, upload(client, readable_pdf()))
        (item,) = deliveries(client, webhook)
        assert item["status"] == "pending"
    finally:
        stack.compose("start", "webhooks")
    assert settled(client, webhook)[0]["status"] == "delivered"


def test_sender_has_no_storage_credentials(stack: Stack) -> None:
    code = "import os; print(*sorted(k for k in os.environ if k.startswith('DOCFLOW_')))"
    names = stack.compose("exec", "-T", "webhooks", "python", "-c", code).split()
    assert names == [
        "DOCFLOW_DATABASE_URL",
        "DOCFLOW_LOG_LEVEL",
        "DOCFLOW_PUBLIC_API_URL",
        "DOCFLOW_QUEUE_URL",
        "DOCFLOW_WEBHOOK_KEY",
        "DOCFLOW_WEBHOOK_PRIVATE_HOSTS",
    ]
    for service in ("worker", "dispatcher"):
        names = stack.compose("exec", "-T", service, "python", "-c", code).split()
        assert "DOCFLOW_WEBHOOK_KEY" not in names
