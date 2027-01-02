"""Sprint 1 kapısı: gerçek tarayıcı ve curl ile tam akış (T04, T05, T06, T09, T11).

Kurulu Google Chrome kullanılır. Başka bir Chromium için `DOCFLOW_BROWSER` dosya yolunu verir.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from random import Random
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import zxingcpp
from PIL import Image
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright

from tests.exam.ubl import invoice_xml
from tests.samples.generate import MIME, Sample, generate
from tests.samples.invoices import Scenario, make_invoice
from tests.samples.others import make_waybill

from .client import A, B, Client, email, readable_pdf, reset_limits
from .conftest import ROOT, Stack
from .test_identity import PASSWORD, join, totp
from .test_reviews import GOOD, review

pytestmark = pytest.mark.stack

READY = 45_000  # ms; belge işlenene kadar
SAMPLES = {sample.name: sample for sample in generate()}
MISSING = {
    "not_found": "Belgede bulunamadı",
    "illegible": "Okunamadı",
    "not_applicable": "Bu belgede geçerli değil",
    "extraction_failed": "Çıkarılamadı",
}


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        path = os.environ.get("DOCFLOW_BROWSER")
        chrome = playwright.chromium
        browser = chrome.launch(executable_path=path) if path else chrome.launch(channel="chrome")
        yield browser
        browser.close()


@pytest.fixture
def page(browser: Browser, stack: Stack) -> Iterator[Page]:
    """A tenant'ında oturum açmış sekme. Betik hatası veya CSP ihlali testi düşürür."""
    reset_limits(stack)
    url = f"http://127.0.0.1:{stack.values['WEB_PORT']}"
    context = browser.new_context(base_url=url, locale="tr-TR")
    problems: list[str] = []
    page = context.new_page()
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on(
        "console",
        lambda m: problems.append(m.text) if "Content Security Policy" in m.text else None,
    )
    sign_in(page, stack, A)
    yield page
    context.close()
    assert problems == []


def sign_in(page: Page, stack: Stack, tenant: str) -> None:
    page.goto("/")
    page.get_by_label("E-posta").fill(email(tenant, "owner"))
    page.get_by_label("Parola").fill(stack.values["DOCFLOW_DEMO_PASSWORD"])
    page.get_by_role("button", name="Giriş yap").click()
    expect(page.get_by_role("heading", name="Belgeler")).to_be_visible()


def choose(page: Page, name: str, content: bytes, mime_type: str = "application/pdf") -> None:
    button = page.get_by_role("button", name="Dosya seç")
    expect(button).to_be_enabled()
    with page.expect_file_chooser() as chooser:
        button.click()
    chooser.value.set_files({"name": name, "mimeType": mime_type, "buffer": content})


def row(page: Page, name: str) -> Any:
    return page.get_by_role("row").filter(has=page.get_by_role("link", name=name, exact=True))


def open_document(page: Page, name: str) -> str:
    page.get_by_role("link", name=name, exact=True).click()
    page.wait_for_url(re.compile("/belgeler/"))
    return page.url.rpartition("/")[2]


def shown(cell: dict[str, Any]) -> str:
    """Değerin ekranda beklenen hali; arayüz kodundan bağımsız yazıldı."""
    value = cell["value"]
    if value is None:
        return MISSING[cell["missing_reason"]]
    if cell["value_type"] == "decimal":
        whole, _, fraction = value.partition(".")
        grouped = f"{int(whole):,}".replace(",", ".")
        return f"{grouped},{fraction}" if fraction else grouped
    if cell["value_type"] == "date":
        return ".".join(reversed(value.split("-")))
    return str(value)


def flat(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    cells = dict(result["fields"])
    for table, rows in result["tables"].items():
        for index, columns in enumerate(rows):
            cells |= {f"{table}[{index}].{name}": cell for name, cell in columns.items()}
    return cells


def answers(sample: Sample) -> dict[str, Any]:
    cells = {name: cell.value for name, cell in sample.fields.items()}
    for index, columns in enumerate(sample.rows):
        cells |= {f"line_items[{index}].{name}": cell.value for name, cell in columns.items()}
    return cells


@pytest.mark.parametrize(
    "name", ["11-sikisik-cok-sayfali", "09-bantli-tevkifat", "05-klasik-cok-oranli"]
)
def test_browser_and_api_show_the_same_result(page: Page, client: Client, name: str) -> None:
    """Sprint 1 kapısı; T01 ve T02'nin mock katmanlarla hali."""
    sample = SAMPLES[name]
    choose(page, sample.filename, sample.content, MIME[sample.format])
    expect(row(page, sample.filename)).to_contain_text("İnceleme bekliyor", timeout=READY)
    document = open_document(page, sample.filename)

    _, key = client.api_key(A, scopes=["results:read"])
    result = client.call("GET", f"/v1/documents/{document}/result", key).json()
    cells = flat(result)
    assert {path: cell["value"] for path, cell in cells.items()} == answers(sample)
    expect(page.locator(".panel [data-path]")).to_have_count(len(cells))
    visible = page.locator(".panel [data-path]").evaluate_all(
        "all => Object.fromEntries(all.map(e => [e.dataset.path,"
        " e.querySelector('.value').textContent]))"
    )
    assert visible == {path: shown(cell) for path, cell in cells.items()}
    expect(page.locator(".reasons")).to_contain_text("Deneme çıkarıcısı")

    with page.expect_download() as download:
        page.get_by_role("link", name="JSON indir").click()
    assert json.loads(Path(download.value.path()).read_bytes()) == result

    # İlk alanın, son sayfadaki toplamın ve son kalemin kaynağı doğru yerde işaretlenir.
    for path in ("supplier_name", "payable_total", list(cells)[-1]):
        evidence = cells[path]["evidence"]
        page.locator(f'.panel [data-path="{path}"]').click()
        expect(page.locator(".source.selected")).to_have_count(1)
        image = page.locator(".page img")
        assert (image.get_attribute("src") or "").endswith(f"/pages/{evidence['page']}")
        image.evaluate("image => image.decode()")
        box, frame = page.locator(".source.selected").bounding_box(), image.bounding_box()
        assert box is not None
        assert frame is not None
        x0, y0 = (box["x"] - frame["x"]), (box["y"] - frame["y"])
        measured = [
            x0 / frame["width"],
            y0 / frame["height"],
            (x0 + box["width"]) / frame["width"],
            (y0 + box["height"]) / frame["height"],
        ]
        assert measured == pytest.approx(evidence["bbox"], abs=0.002)


def test_document_is_corrected_and_approved(page: Page, client: Client) -> None:
    """T07 ve T08 ekrandan: düzeltme, yeniden denetim, başkasının araya girmesi, onay."""
    sample = SAMPLES["12-sikisik-fatura-no-yok"]
    choose(page, "e2e-onay.pdf", sample.content, MIME[sample.format])
    expect(row(page, "e2e-onay.pdf")).to_contain_text("İnceleme bekliyor", timeout=READY)
    document = open_document(page, "e2e-onay.pdf")
    path, headers = f"/v1/documents/{document}/result", client.session(A)
    before = client.call("GET", path, headers).json()
    reasons, bar = page.locator(".reasons"), page.locator(".decide")
    expect(reasons).to_contain_text("Zorunlu alan eksik.")

    def fill(field: str, label: str, value: str) -> None:
        page.locator(f'.panel [data-path="{field}"]').click()
        page.get_by_label(f"{label}: doğru değer").fill(value)

    def save() -> None:
        bar.get_by_role("button", name="Kaydet ve denetle").click()

    fill("invoice_number", "Fatura numarası", "ORN2026000000001")
    fill("total", "Vergiler dahil toplam", "1,00")
    expect(bar).to_contain_text("2 değişiklik kaydedilmedi.")
    save()
    expect(page.get_by_text("Revizyon 2")).to_be_visible()
    expect(reasons).not_to_contain_text("Zorunlu alan eksik.")
    expect(reasons).to_contain_text("genel toplamı vermiyor")

    # Başka biri aynı belgeyi değiştirir; yazılan kaybolmaz, son hâli istenince gelir.
    other = {
        "action": "save",
        "expected_revision": 2,
        "changes": [{"path": "supplier_name", "value": "Araya Giren Ltd."}],
    }
    review = f"/v1/reviews/{document}"
    assert client.call("PATCH", review, client.session(A, "admin"), other).status_code == 200
    total = shown(before["fields"]["total"])
    fill("total", "Vergiler dahil toplam", total)
    save()
    page.get_by_role("button", name="Son hâlini yükle").click()
    expect(page.locator('.panel [data-path="supplier_name"]')).to_contain_text("Araya Giren Ltd.")
    fill("total", "Vergiler dahil toplam", total)
    save()
    expect(page.get_by_text("Revizyon 4")).to_be_visible()
    expect(reasons).not_to_contain_text("genel toplamı vermiyor")

    page.get_by_text("Değişiklik geçmişi").click()
    history = page.locator(".history li")
    expect(history).to_have_count(4)
    expect(history.first).to_contain_text("Siz")

    bar.get_by_role("button", name="Onayla").click()
    bar.get_by_role("button", name=re.compile("onayla", re.IGNORECASE)).click()
    expect(page.get_by_text("Onaylandı:")).to_be_visible()
    expect(bar).to_have_count(0)
    after = client.call("GET", path, headers).json()
    assert (after["status"], after["revision"], after["verified"]) == ("approved", 4, True)
    assert after["fields"]["total"]["value"] == before["fields"]["total"]["value"]
    assert after["fields"]["supplier_name"]["value"] == "Araya Giren Ltd."
    page.get_by_role("link", name="← Belgeler").click()
    expect(row(page, "e2e-onay.pdf")).to_contain_text("Onaylandı")


def test_e_invoice_xml_is_shown(page: Page) -> None:
    rng = Random(3)  # noqa: S311
    invoice = make_invoice(rng, Scenario("sade"), "tr")
    xml = '<?xml version="1.0" encoding="UTF-8"?>' + invoice_xml(rng, invoice)
    choose(page, "e2e-fatura.xml", xml.encode(), "text/xml")
    expect(row(page, "e2e-fatura.xml")).to_contain_text("İnceleme", timeout=READY)
    open_document(page, "e2e-fatura.xml")
    viewer = page.get_by_role("region", name="e-Fatura XML dosyası")
    expect(viewer).to_contain_text("Mali mühür doğrulanmadı")
    page.get_by_role("button", name=re.compile("Fatura numarası")).click()
    expect(viewer).to_contain_text(f"cbc:ID: {invoice.number}")


def test_bad_files_are_explained(page: Page) -> None:
    """T04."""
    choose(page, "e2e-bozuk.pdf", b"%PDF-1.7\n%%EOF\n")
    expect(row(page, "e2e-bozuk.pdf")).to_contain_text(
        "Dosya bozuk veya açılamıyor.", timeout=READY
    )
    choose(page, "e2e-sifreli.pdf", readable_pdf(encrypt="parola"))
    expect(row(page, "e2e-sifreli.pdf")).to_contain_text("parola korumalı", timeout=READY)
    choose(page, "e2e-uzun.pdf", readable_pdf(11))
    expect(row(page, "e2e-uzun.pdf")).to_contain_text("10 sayfa sınırını aşıyor", timeout=READY)
    uploads = page.get_by_role("list", name="Yüklemeler")
    for name, content, message in (
        ("e2e-sahte.pdf", b"PDF olmayan metin", "Yalnızca PDF, JPEG, PNG ve e-Fatura"),
        ("e2e-buyuk.pdf", b"%PDF-1.7\n".ljust(15 * 1024 * 1024 + 1), "15 MB sınırını aşıyor"),
    ):
        choose(page, name, content)
        item = uploads.get_by_role("listitem").filter(has_text=name)
        expect(item).to_contain_text(message)
        expect(row(page, name)).to_have_count(0)


def test_own_tax_ids_are_saved(page: Page) -> None:
    page.get_by_role("link", name="Ayarlar").click()
    box, save = (
        page.get_by_label("Kendi vergi numaralarınız"),
        page.get_by_role("button", name="Kaydet"),
    )
    box.fill("1234567891")
    save.click()
    expect(page.locator(".notice.error")).to_contain_text("Numaralardan biri geçersiz")
    box.fill("123 456 78 90\n100-000-001-46")
    save.click()
    expect(page.get_by_role("status")).to_contain_text("Ayarlar kaydedildi")
    page.reload()
    expect(box).to_have_value("1234567890\n10000000146")
    box.fill("")
    save.click()
    expect(page.get_by_role("status")).to_contain_text("Ayarlar kaydedildi")
    page.reload()
    expect(box).to_have_value("")


def test_document_is_deleted(page: Page, client: Client) -> None:
    """Süre ayardan değişir, yaklaşan silme uyarılır, silinen belge listeden kalkar."""
    page.get_by_role("link", name="Ayarlar").click()
    days = page.get_by_label("Belgeleri saklama süresi (gün)")
    expect(days).to_have_value("30")
    save = page.get_by_role("button", name="Kaydet")
    days.fill("5")
    save.click()
    expect(page.get_by_role("status")).to_contain_text("Ayarlar kaydedildi")
    try:
        page.goto("/")
        name = "silinecek.pdf"
        choose(page, name, readable_pdf())
        expect(row(page, name)).to_contain_text("İnceleme bekliyor", timeout=READY)
        expect(row(page, name).locator(".expiry")).to_contain_text("silinecek")
        document = open_document(page, name)
        expect(page.locator(".notice")).to_contain_text(["Saklama süresi doluyor"])
        page.get_by_role("button", name="Belgeyi sil").click()
        page.get_by_role("button", name="Kalıcı olarak sil").click()
        expect(page.get_by_role("heading", name="Belgeler")).to_be_visible()
        expect(row(page, name)).to_have_count(0)
        path = f"/v1/documents/{document}"
        assert client.call("GET", path, client.session(A)).status_code == 410
    finally:
        settings = {"tax_ids": [], "retention_days": 30}
        answer = client.call("PUT", "/v1/tenant/settings", client.session(A), settings)
        assert answer.status_code == 200


def test_flow_is_added_and_used(page: Page, client: Client) -> None:
    """Ayarlardan açılan Flow'a belge yüklenir; arşivlenince seçenek olmaktan çıkar."""
    page.get_by_role("link", name="Ayarlar").click()
    flows = page.get_by_role("region", name="Flow'lar")
    flows.get_by_role("button", name="Yeni Flow").click()
    flows.get_by_label("Ad", exact=True).fill("E2E masrafları")
    flows.get_by_label("Saklama süresi (gün)").fill("3000")
    flows.get_by_role("button", name="Oluştur").click()
    expect(flows.get_by_role("alert")).to_contain_text("uzun olamaz")
    flows.get_by_label("Saklama süresi (gün)").fill("5")
    flows.get_by_role("button", name="Oluştur").click()
    added = flows.get_by_role("row").filter(has_text="E2E masrafları")
    expect(added).to_contain_text("5 gün")
    expect(added).to_contain_text("Etkin")

    page.get_by_role("link", name="DocFlow AI").click()
    page.locator(".drop select").select_option(label="E2E masrafları")
    choose(page, "e2e-flow.pdf", readable_pdf())
    expect(row(page, "e2e-flow.pdf")).to_contain_text("İnceleme bekliyor", timeout=READY)
    document = open_document(page, "e2e-flow.pdf")
    headers = client.session(A)
    flow = client.call("GET", f"/v1/documents/{document}", headers).json()["flow_id"]
    stored = client.call("GET", f"/v1/flows/{flow}", headers).json()
    assert (stored["name"], stored["retention_days"]) == ("E2E masrafları", 5)

    page.get_by_role("link", name="Ayarlar").click()
    added.get_by_role("button", name="Arşivle").click()
    expect(added).to_contain_text("Arşivde")
    page.get_by_role("link", name="DocFlow AI").click()
    expect(page.get_by_role("button", name="Dosya seç")).to_be_enabled()
    expect(page.get_by_role("option", name="E2E masrafları")).to_have_count(0)


def test_invited_member_joins_and_is_removed(page: Page, browser: Browser, stack: Stack) -> None:
    """Davet, katılma, parola değiştirme ve çıkarma; belirteç hiçbir servisin günlüğüne düşmez."""
    address, first, second = f"{uuid4()}@davet.example", "ilk-uzun-parola", "ikinci-uzun-parola"
    page.get_by_role("link", name="Ayarlar").click()
    page.get_by_role("link", name="Üyeler").click()
    form = page.locator("form")
    form.get_by_label("E-posta").fill(address)
    form.get_by_label("Rol").select_option("İnceleyen")
    page.get_by_role("button", name="Davet bağlantısı oluştur").click()
    link = page.get_by_label(f"Davet bağlantısı: {address}").input_value()

    context = browser.new_context(locale="tr-TR")
    guest = context.new_page()
    guest.goto(link)
    expect(guest.get_by_text("İnceleyen rolüyle davet edildiniz")).to_be_visible()
    assert "#" not in guest.url
    guest.get_by_label("Parola", exact=True).fill("kisa")
    guest.get_by_role("button", name="Katıl").click()
    expect(guest.get_by_role("main").get_by_role("alert")).to_contain_text("En az 12 karakter")
    guest.get_by_label("Parola", exact=True).fill(first)
    guest.get_by_role("button", name="Katıl").click()
    guest.get_by_role("link", name="Giriş yap").click()
    guest.get_by_label("E-posta").fill(address)
    guest.get_by_label("Parola").fill(first)
    guest.get_by_role("button", name="Giriş yap").click()
    guest.get_by_role("link", name="Ayarlar").click()
    guest.get_by_role("link", name="Hesabım").click()
    expect(guest.get_by_role("link", name="Üyeler")).to_have_count(0)
    guest.get_by_label("Mevcut parola").fill(first)
    guest.get_by_label("Yeni parola").fill(second)
    guest.get_by_role("button", name="Parolayı değiştir").click()
    expect(guest.get_by_text("Parolanız değişti")).to_be_visible()

    page.reload()
    page.get_by_role("button", name=f"Parola bağlantısı: {address}").click()
    reset = page.get_by_label(f"Parola bağlantısı: {address}").and_(page.locator("input"))
    other = reset.input_value()
    page.get_by_role("button", name=f"Çıkar: {address}").click()
    page.get_by_role("button", name="Üyeyi çıkar").click()
    expect(page.get_by_text(f"Çıkarıldı: {address}")).to_be_visible()
    guest.reload()
    guest.wait_for_url(re.compile("/giris"))
    guest.goto(other)  # çıkarılan kişinin parola bağlantısı da düşer
    expect(guest.get_by_role("main").get_by_role("alert")).to_contain_text("Bu bağlantı geçersiz")
    context.close()

    logs = stack.compose("logs", "web", "api")
    assert "/v1/auth/invitation" in logs
    for secret in (link.partition("#")[2], other.partition("#")[2], first, second, address):
        assert secret not in logs


def test_second_step_is_set_up_and_used(client: Client, browser: Browser, stack: Stack) -> None:
    """Karekod ekrandan okunur; kurulan hesap parola ve kurtarma koduyla girer."""
    address, _ = join(client, A, "viewer")
    context = browser.new_context(locale="tr-TR")
    guest = context.new_page()

    def sign_in() -> None:
        guest.goto(f"http://127.0.0.1:{stack.values['WEB_PORT']}/giris")
        guest.get_by_label("E-posta").fill(address)
        guest.get_by_label("Parola").fill(PASSWORD)
        guest.get_by_role("button", name="Giriş yap").click()

    sign_in()
    guest.get_by_role("link", name="Ayarlar").click()
    guest.get_by_role("link", name="Hesabım").click()
    guest.get_by_label("Parolanız").fill(PASSWORD)
    guest.get_by_role("button", name="Kurulumu başlat").click()
    secret = guest.get_by_label("bu anahtarı elle girin").input_value()
    picture = guest.get_by_role("img", name="Doğrulama uygulaması için karekod").screenshot()
    (found,) = zxingcpp.read_barcodes(Image.open(io.BytesIO(picture)))
    assert found.text.startswith("otpauth://totp/DocFlow%20AI:")
    assert f"secret={secret}&" in found.text
    guest.get_by_label("Uygulamadaki altı haneli kod").fill(totp(secret))
    guest.get_by_role("button", name="Kodu doğrula ve aç").click()
    recovery = guest.get_by_role("group", name="Kurtarma kodları").get_by_role("listitem")
    expect(recovery).to_have_count(10)
    code = recovery.first.inner_text()
    guest.get_by_role("button", name="Kodları kaydettim").click()
    expect(guest.get_by_text("Kalan kurtarma kodu: 10")).to_be_visible()

    context.clear_cookies()
    sign_in()
    guest.get_by_label("Doğrulama kodu").fill("000")
    guest.get_by_role("button", name="Giriş yap").click()
    expect(guest.get_by_role("main").get_by_role("alert")).to_contain_text("Kod hatalı")
    guest.get_by_label("Doğrulama kodu").fill(code)
    guest.get_by_role("button", name="Giriş yap").click()
    expect(guest.get_by_role("link", name="Ayarlar")).to_be_visible()
    context.close()
    logs = stack.compose("logs", "web", "api")
    for value in (secret, code):
        assert value not in logs


def test_api_key_is_created_used_and_revoked(page: Page, client: Client) -> None:
    name = f"Muhasebe {uuid4().hex[:6]}"
    page.get_by_role("link", name="Ayarlar").click()
    page.get_by_role("link", name="API anahtarları").click()
    page.get_by_label("Ad", exact=True).fill(name)
    page.get_by_role("button", name="Anahtar oluştur").click()
    secret = page.get_by_label(f"Anahtar: {name}").input_value()
    headers = {"X-API-Key": secret}
    assert client.call("GET", "/v1/documents", headers).status_code == 200
    assert client.call("GET", "/v1/webhooks", headers).status_code == 403  # seçilmeyen izin
    page.reload()
    assert secret not in page.content()
    found = page.get_by_role("row").filter(has_text=name)
    expect(found).not_to_contain_text("Hiç kullanılmadı")
    found.get_by_role("button", name="İptal et").click()
    page.get_by_role("button", name="Anahtarı iptal et").click()
    expect(page.get_by_text(f"İptal edildi: {name}")).to_be_visible()
    assert client.call("GET", "/v1/documents", headers).status_code == 401


def test_rejected_type_is_processed_anyway(page: Page) -> None:
    choose(page, "e2e-irsaliye.pdf", make_waybill()[0])
    expect(row(page, "e2e-irsaliye.pdf")).to_contain_text("İnceleme bekliyor", timeout=READY)
    open_document(page, "e2e-irsaliye.pdf")
    page.get_by_role("button", name="Yine de işle").click()
    expect(page.get_by_text("Revizyon 2")).to_be_visible(timeout=READY)
    expect(page.get_by_role("button", name="Onayla")).to_be_visible()
    expect(page.get_by_text("Belge, Flow'un işlediği türde değil.")).to_have_count(0)


def test_lost_response_does_not_duplicate_the_document(
    page: Page, admin: psycopg.Connection[Any]
) -> None:
    """T05: sunucu belgeyi aldı, yanıt yolda kayboldu; kullanıcı yeniden dener."""
    statuses: list[int] = []

    def lose_first_response(route: Route) -> None:
        if route.request.method != "POST" or statuses:
            route.fallback()
            return
        statuses.append(route.fetch().status)
        route.abort("connectionreset")

    page.route("**/v1/documents", lose_first_response)
    choose(page, "e2e-tekrar.pdf", readable_pdf())
    item = page.get_by_role("list", name="Yüklemeler").get_by_role("listitem")
    expect(item).to_contain_text("Hizmete ulaşılamıyor")
    item.get_by_role("button", name="Yeniden dene").click()
    expect(page.get_by_text("1 belge yüklendi.")).to_be_visible()
    expect(row(page, "e2e-tekrar.pdf")).to_have_count(1)
    assert statuses == [202]
    count = admin.execute("SELECT count(*) FROM document WHERE filename = 'e2e-tekrar.pdf'")
    assert count.fetchone() == (1,)


def test_other_tenants_document_does_not_exist(page: Page, stack: Stack) -> None:
    """T06: adresi bilmek yetmez."""
    choose(page, "e2e-gizli.pdf", readable_pdf())
    expect(row(page, "e2e-gizli.pdf")).to_contain_text("İnceleme bekliyor", timeout=READY)
    document = open_document(page, "e2e-gizli.pdf")
    page.get_by_role("button", name="Çıkış yap").click()
    page.wait_for_url("**/giris")
    sign_in(page, stack, B)
    expect(row(page, "e2e-gizli.pdf")).to_have_count(0)
    page.goto(f"/belgeler/{document}")
    expect(page.get_by_text("Belge bulunamadı.")).to_be_visible()
    expect(page.get_by_text("e2e-gizli.pdf")).to_have_count(0)
    for path in ("", "/result", "/pages/1"):
        assert page.request.get(f"/v1/documents/{document}{path}").status == 404


def test_result_arrives_after_the_worker_died(
    page: Page, stack: Stack, admin: psycopg.Connection[Any]
) -> None:
    """T09: worker işi almışken ölür; sayfa yenilenmeden sonuç gelir."""
    stack.kill("worker")
    try:
        choose(page, "e2e-kesinti.pdf", readable_pdf())
        expect(row(page, "e2e-kesinti.pdf")).to_contain_text("Sırada")
        document = open_document(page, "e2e-kesinti.pdf")
        expect(page.get_by_text("Belge işleniyor.")).to_be_visible()
        # Ölen worker'ın bıraktığı hal: iş çalışıyor görünür, kilidinin süresi dolmuştur.
        admin.execute(
            "UPDATE processing_job SET status = 'running', runs = 1, started_at = now(),"
            " locked_until = now() - interval '1 second' WHERE document_id = %s",
            [UUID(document)],
        )
        admin.execute(
            "UPDATE outbox_event SET dispatched_at = now() - interval '1 minute' WHERE"
            " payload->>'job_id' = (SELECT id::text FROM processing_job WHERE document_id = %s)",
            [UUID(document)],
        )
    finally:
        stack.up()
    expect(page.get_by_text("İnceleme nedenleri")).to_be_visible(timeout=READY)
    runs = admin.execute("SELECT runs FROM processing_job WHERE document_id = %s", [UUID(document)])
    assert runs.fetchall() == [(2,)]


def test_curl_flow(stack: Stack, tmp_path: Path) -> None:
    """Aynı akış yalnızca API anahtarıyla; sonunda iptal edilen anahtar 401 alır (T11)."""
    reset_limits(stack)
    sample = SAMPLES["01-klasik-sade"]
    file = tmp_path / sample.filename
    file.write_bytes(sample.content)
    done = subprocess.run(  # noqa: S603
        [str(ROOT / "scripts" / "smoke.sh"), str(file)],
        env=os.environ | stack.values,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr + done.stdout
    cells = flat(json.loads(done.stdout))
    assert {path: cell["value"] for path, cell in cells.items()} == answers(sample)
    assert "İptal edilen anahtar: 401" in done.stderr
    assert stack.values["DOCFLOW_DEMO_PASSWORD"] not in done.stderr


def test_document_type_is_defined_and_taught(page: Page, client: Client) -> None:
    """Yeni tür açılır; onaylanan belge örnek yapılır, Türler'de görünür ve kaldırılır."""
    page.get_by_role("link", name="Türler").click()
    page.get_by_role("button", name="Yeni belge türü").click()
    page.get_by_label("Belge türünün adı").fill("Uçuş evrakı")
    for index, name in enumerate(("Uçuş no", "Kalkış günü"), 1):
        page.get_by_label(f"{index}. bilginin adı").fill(name)
    page.get_by_label("2. bilginin türü").select_option("Tarih")
    page.get_by_role("button", name="3. bilgiyi kaldır").click()
    page.get_by_role("button", name="Türü oluştur").click()
    expect(page.get_by_role("status")).to_contain_text("Uçuş evrakı oluşturuldu")
    folder = page.get_by_role("listitem").filter(
        has=page.get_by_role("heading", name="Uçuş evrakı")
    )
    expect(folder).to_contain_text("2 alan")
    expect(folder).to_contain_text("Henüz örnek yok")
    page.get_by_role("button", name="Düzenle: Uçuş evrakı").click()
    page.get_by_role("button", name="Bilgi ekle").click()
    page.get_by_label("3. bilginin adı").fill("Koltuk")
    page.get_by_role("button", name="Değişiklikleri kaydet").click()
    expect(page.get_by_role("status")).to_contain_text("Uçuş evrakı güncellendi")
    expect(folder).to_contain_text("3 alan")
    folder.get_by_role("link", name="Örnek yükle").click()
    expect(page.get_by_role("heading", name="Uçuş evrakı")).to_be_visible()

    # Öbür testler tek Flow'la çalışır; açılan tür arşive kalkar.
    headers = client.session(A)
    flows = client.call("GET", "/v1/flows", headers).json()["items"]
    made = next(flow["id"] for flow in flows if flow["name"] == "Uçuş evrakı")
    archived = client.call("PATCH", f"/v1/flows/{made}", headers, {"status": "archived"})
    assert archived.status_code == 200
    page.get_by_role("link", name="Alış faturaları", exact=True).click()
    choose(page, "ornek.pdf", SAMPLES[GOOD].content)
    expect(row(page, "ornek.pdf")).to_contain_text("İnceleme bekliyor", timeout=READY)
    document = open_document(page, "ornek.pdf")
    assert review(client, document, "approve").status_code == 200
    page.reload()
    page.get_by_role("button", name="Örnek yap").click()
    expect(page.get_by_text("Bu belge bir örnek.")).to_be_visible()
    page.get_by_role("link", name="Türler").click()
    page.get_by_text("Örnekleri göster").click()
    page.get_by_role("button", name="Örneği kaldır: ornek.pdf").click()
    question = page.get_by_role("group", name="Örneği kaldır: ornek.pdf")
    question.get_by_role("button", name="Kaldır", exact=True).click()
    expect(page.get_by_role("link", name="ornek.pdf")).to_have_count(0)
