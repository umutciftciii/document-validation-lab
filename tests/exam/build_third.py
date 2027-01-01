"""Üçüncü Türkçe sınav seti: başkalarının yazdığı gerçek e-Fatura tasarımları, uydurma veriler.

    uv run --with lxml==6.1.3 python -m tests.exam.build_third <tasarımlar> <klasör>

Tasarımlar (XSLT) depoya konmaz; adresleri ve özetleri tasarimlar.json içindedir, dosya adı
`<numara>.xslt` olur. Logolar, imzalar ve firma bilgileri çıkarılır. Tasarımın basmadığı değer
cevapta boştur: önce her değeri ayırt edilebilen bir faturayla neyin basıldığı ölçülür.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from random import Random
from typing import Any

import pypdfium2
import zxingcpp
from lxml import etree  # type: ignore[import-untyped]
from playwright.sync_api import Page, Route, sync_playwright

from tests.samples.generate import as_json, dump
from tests.samples.invoices import (
    NOT_APPLICABLE,
    NOT_FOUND,
    Invoice,
    Line,
    Scenario,
    make_invoice,
)
from tests.samples.layouts import Cell
from tests.samples.scan import QUALITIES, scan, to_jpeg, to_pdf, to_png

from .build import KINDS, MARKS
from .documents import THIRD_ANSWERS, checked
from .ubl import invoice_xml

SEED = 20270103
DESIGNS = json.loads((Path(__file__).parent / "tasarimlar.json").read_text(encoding="utf-8"))
# Gelir İdaresi'nin kendi tasarımı ve türevleri en sık rastlananlardır; birden çok kez geçer.
REPEATED = ("007", "007", "006", "015", "021", "050")
GROSS_LINES = ("075", "076")  # satır tutarını iskontosuz basar; iskontolu faturada kullanılmaz
S = Scenario
SCENARIOS = (
    *(S("sade", lines=n) for n in (1, 1, 2, 2, 3, 3, 4, 5, 6, 8)),
    S("iki-oran", rates=(10, 20), lines=4),
    S("uc-oran", rates=(1, 10, 20), lines=6),
    S("iskonto", discount=True, lines=3),
    S("iskonto", discount=True, lines=5),
    S("tevkifat", withholding="9/10", lines=1),
    S("tevkifat", withholding="5/10", lines=2),
    S("doviz", currency="USD", lines=2),
    S("doviz", currency="EUR", lines=3),
    S("cok-sayfali", lines=34),
    S("talimat", injection=True),
)
SUPPLIERS = (
    "TASLAKOĞLU OTOMOTİV SANAYİ VE TİCARET LİMİTED ŞİRKETİ",
    "Bilinmez Elektronik Haberleşme San. ve Tic. A.Ş.",
    "KURMACA DEMİR ÇELİK ANONİM ŞİRKETİ",
    "Olmayan Diyar Turizm İnşaat Gıda Ltd. Şti.",
    "MASALCI KIRTASİYE OFİS MALZEMELERİ PAZARLAMA DAĞITIM VE TİC. LTD. ŞTİ.",
    "Farazi Bulut Bilişim A.Ş.",
    "ÇINARALTI HAYALİ TARIM ÜRÜNLERİ A.Ş.",
    "Uydurukçu Hırdavat Nalburiye",
    "ŞİMDİLİK ÖRNEK MAKİNA İMALAT SAN. TİC. LTD. ŞTİ.",
    "Yalancıktan Danışmanlık Eğitim Hizmetleri Ltd. Şti.",
    "İĞDE KURGUSAL MOBİLYA DEKORASYON A.Ş.",
    "Gerçekdışı Enerji Sistemleri A.Ş.",
)
BUYERS = (
    "BENZETİM GIDA VE İHTİYAÇ MADDELERİ A.Ş.",
    "Misal Teknoloji Yatırımları Ltd. Şti.",
    "ÖRNEKLEME SAĞLIK HİZMETLERİ ANONİM ŞİRKETİ",
)
ITEMS = (
    "MOTOR YAĞI 5W-30 4 LT",
    "Kablo kanalı 40x25 mm beyaz",
    "AYLIK MUHASEBE HİZMET BEDELİ",
    "Galvaniz boru 2'' 6 mt",
    "A4 FOTOKOPİ KAĞIDI 80 GR",
    "Bulut sunucu aboneliği (Ocak 2026)",
    "ŞERİT TESTERE AĞZI 27x0,90",
    "Domates fidesi, tüplü",
    "Kargo bedeli",
    "AKILLI TELEFON KILIFI SİLİKON",
    "Hidrofor pompası 1,5 HP",
    "İŞ MAKİNASI KİRALAMA",
    "Ofis koltuğu fileli, siyah",
    "SSD DİSK 1 TB NVMe",
    "Organik gübre 25 kg çuval",
    "PASLANMAZ DİRSEK 90° DN50",
    "Yerinde teknik servis ücreti",
    "ÇAY BARDAĞI 6'LI TAKIM",
)
# Tasarımların içinde kalmış firma, banka ve yer tutucu yazıları.
LEFTOVERS = re.compile(
    r"\{\{[A-Z.]+\}\}|TR ?\d\d(?:\s*\d){22}|NİLVERA[^<]*|Nilvera|POLEN YAZILIM - VİO TİCARİ"
    r"|SKYLOG YAZILIM - SkyERP|Odoo 2KB[^<]*|2kb\.com\.tr|ÇIKRIKÇILAR|PURSAKLAR|FİNANSBANK"
    r"|https://(?:portal\.uyumsoft|earsiv\.efinans)[^<\s\"]*|(?:1753|537) ?- ?\d+(?:-\d+)?|Fulya"
)
FOOTER = "SENTETİK TEST BELGESİ - MALİ DEĞERİ YOKTUR"
SENTINEL = Invoice(
    language="tr",
    supplier_name="SAPTAMA SATICISI",
    supplier_tax_id="0000112233",
    buyer_name="SAPTAMA ALICISI",
    buyer_tax_id="0000445566",
    number="SPT2026000000001",
    issue_date=date(2026, 3, 17),
    currency="TRY",
    lines=(
        Line("SAPTAMAKALEMI", Decimal("37"), Decimal("613.57"), Decimal(0), 20, Decimal("7151.91")),
    ),
    taxes=((20, Decimal("2468.13")),),
    subtotal=Decimal("81234.56"),
    tax_total=Decimal("9753.19"),
    total=Decimal("65432.17"),
    withholding_ratio="5/10",
    withholding=Decimal("1357.24"),
    payable=Decimal("48613.72"),
    note=None,
    qr=None,
    reasons=(),
)
PARSER = etree.XMLParser(no_network=True, resolve_entities="internal", huge_tree=True)


def qr_image(invoice: Invoice) -> str:
    content = {
        "vkntckn": invoice.supplier_tax_id,
        "avkntckn": invoice.buyer_tax_id,
        "senaryo": "TEMELFATURA",
        "tip": "TEVKIFAT" if invoice.withholding is not None else "SATIS",
        "tarih": str(invoice.issue_date),
        "no": invoice.number,
        "parabirimi": invoice.currency,
        "malhizmettoplam": str(invoice.subtotal),
        **{f"hesaplanankdv({rate})": str(amount) for rate, amount in invoice.taxes},
        "vergidahil": str(invoice.total),
        "odenecek": str(invoice.payable),
    }
    code = zxingcpp.create_barcode(json.dumps(content), zxingcpp.BarcodeFormat.QRCode)
    svg = zxingcpp.write_barcode_to_svg(code)
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def html(design: bytes, rng: Random, invoice: Invoice) -> str:
    """Yabancı tasarım ne dosya açabilir ne ağa çıkar; betikleri atılır."""
    style = etree.XSLT(
        etree.fromstring(design.strip(), PARSER), access_control=etree.XSLTAccessControl.DENY_ALL
    )
    text = str(style(etree.fromstring(invoice_xml(rng, invoice).encode())))
    text = re.sub(r"(?is)<script\b.*?</script>|<script[^>]*/>|<\?xml[^>]*\?>", "", text)
    text = re.sub(r"(?is)(<div[^>]*id=\"qrvalue\"[^>]*>).*?(</div>)", r"\1\2", text)
    text = LEFTOVERS.sub("", text)
    # Logo, mühür ve imzalar: yerleri kalır, kendileri kalkar.
    blank = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
    text = re.sub(r"data:image/[^\"')]*", blank, text)
    text = re.sub(r"(?i) alt=(\"[^\"]*\"|'[^']*')", ' alt=""', text)
    image = f'<img src="{qr_image(invoice)}" style="width:110px;height:110px">'
    return re.sub(r"(?is)(<div[^>]*id=\"qrcode\"[^>]*>)", rf"\1{image}", text, count=1)


def render(page: Page, text: str) -> bytes:
    page.set_content(text)
    width = page.evaluate(
        "Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)"
    )
    return page.pdf(
        format="A4",
        print_background=True,
        scale=max(0.5, min(1.0, 740 / width)),
        margin={"top": "8mm", "bottom": "12mm", "left": "7mm", "right": "7mm"},
        display_header_footer=True,
        header_template="<span></span>",
        footer_template=f'<div style="font-size:6pt;width:100%;text-align:center">{FOOTER}</div>',
    )


@dataclass(frozen=True)
class Hit:
    raw: str
    page: int
    box: tuple[float, float, float, float]

    @property
    def middle(self) -> float:
        return (self.box[1] + self.box[3]) / 2


class Printed:
    """Basılan PDF'in metni; bir değerin nerede ve hangi yazımla durduğunu bulur."""

    def __init__(self, content: bytes) -> None:
        self.pages: list[tuple[str, list[Any]]] = []
        document = pypdfium2.PdfDocument(content)
        for page in document:
            width, height = page.get_size()
            text_page = page.get_textpage()
            letters: list[str] = []
            boxes: list[Any] = []
            for index in range(text_page.count_chars()):
                letter = text_page.get_text_range(index, 1)
                if not letter.strip():
                    letters.append(" ")
                    boxes.append(None)
                    continue
                left, bottom, right, top = text_page.get_charbox(index)
                for part in letter:
                    letters.append(part)
                    boxes.append(
                        (left / width, 1 - top / height, right / width, 1 - bottom / height)
                    )
            self.pages.append(("".join(letters), boxes))

    def find(self, pattern: str) -> list[Hit]:
        """Sayfadaki yerine göre sıralı; PDF'in kendi sırası görünen sıra değildir."""
        hits = []
        for number, (text, boxes) in enumerate(self.pages, 1):
            for hit in re.finditer(pattern, text):
                place = [box for box in boxes[hit.start() : hit.end()] if box]
                xs0, ys0, xs1, ys1 = zip(*place, strict=True)
                box = (min(xs0), min(ys0), max(xs1), max(ys1))
                hits.append(Hit(" ".join(hit.group().split()), number, box))
        return sorted(hits, key=lambda hit: (hit.page, hit.box[1], hit.box[0]))


def words(value: str) -> str:
    return r"\s*".join(re.escape(letter) for letter in value if letter.strip())


def amount(value: Decimal) -> str:
    """1.234,56 · 1,234.56 · 1234,5 · 1234.5600: aynı sayının bütün yazımları."""
    whole, _, fraction = f"{value:f}".partition(".")
    groups = f"{int(whole):,}".split(",")
    fraction = fraction.rstrip("0")
    tail = rf"(?:[.,]{fraction}0*)" if fraction else r"(?:[.,]0+)?"
    return rf"(?<![\d.,]){'[.,]?'.join(groups)}{tail}(?![\d]|[.,]\d)"


def day(value: date) -> str:
    d, m, y = f"{value:%d}", f"{value:%m}", f"{value:%Y}"
    return rf"{d}\s*[-./]\s*{m}\s*[-./]\s*{y}|{y}-{m}-{d}"


def shown(page: Page, design: bytes, invoice: Invoice) -> set[str]:
    """Tasarımın bastığı alanlar. Bazı satırlar yalnızca tevkifatlı veya iskontolu faturadadır."""
    probe = SENTINEL
    if invoice.withholding is None:
        probe = replace(probe, withholding=None, withholding_ratio=None)
    printed = Printed(render(page, html(design, Random(1), probe)))  # noqa: S311
    line = SENTINEL.lines[0]
    probes = {
        "supplier_name": words(SENTINEL.supplier_name),
        "supplier_tax_id": r"0000112233",
        "invoice_number": words(str(SENTINEL.number)),
        "issue_date": day(date(2026, 3, 17)),
        "subtotal": amount(SENTINEL.subtotal),
        "tax_total": amount(SENTINEL.tax_total),
        "single_tax": amount(SENTINEL.taxes[0][1]),
        "total": amount(SENTINEL.total),
        "withholding_total": amount(Decimal("1357.24")),
        "payable_total": amount(SENTINEL.payable),
        "description": words(line.description),
        "quantity": amount(line.quantity),
        "unit_price": amount(line.unit_price),
        "line_total": amount(line.total),
        "gross_line": amount(Decimal("22702.09")),
    }
    return {name for name, pattern in probes.items() if printed.find(pattern)}


def cell(found: Hit | None, value: Any, kind: str, reason: str = NOT_FOUND) -> Cell:
    if found is None:
        return Cell(None, kind, missing_reason=reason)
    return Cell(str(value), kind, found.raw, None, found.page, found.box)


def must(name: str, hits: list[Hit]) -> list[Hit]:
    """Basıldığı bilinen değer bulunamazsa set üretilmez."""
    if not hits:
        raise ValueError(f"basılması gereken değer bulunamadı: {name}")
    return hits


def answers(
    printed: Printed, invoice: Invoice, known: set[str]
) -> tuple[dict[str, Cell], list[dict[str, Cell]]]:
    rows: list[dict[str, Cell]] = []
    used: list[Hit] = []
    for line in invoice.lines:
        name = next(
            h for h in must("açıklama", printed.find(words(line.description))) if h not in used
        )
        used.append(name)
        row = {"description": cell(name, line.description, "string")}
        for key, value, side in (
            ("quantity", line.quantity, 0),
            ("unit_price", line.unit_price, 0),
            ("line_total", line.total, -1),
        ):
            spot = None
            if key in known or (key == "line_total" and "gross_line" in known):
                near = [
                    hit
                    for hit in printed.find(amount(value))
                    if hit.page == name.page
                    and hit.box[0] > name.box[2]
                    and abs(hit.middle - name.middle) < 0.012
                ]
                spot = sorted(must(key, near), key=lambda hit: hit.box[0])[side]
            row[key] = cell(spot, value, "decimal")
        rows.append(row)
    end = (used[-1].page, used[-1].box[3] + 0.005)
    top = used[0]

    def total(name: str, value: Decimal | None) -> Cell:
        seen = name in known or (
            name == "tax_total" and "single_tax" in known and len(invoice.taxes) == 1
        )
        if value is None or not seen:
            missing = NOT_APPLICABLE if name == "withholding_total" else NOT_FOUND
            return cell(None, None, "decimal", missing)
        hits = printed.find(amount(value))
        below = [hit for hit in hits if (hit.page, hit.middle) > end]
        above = [hit for hit in hits if (hit.page, hit.middle) < (top.page, top.box[1] - 0.01)]
        return cell(must(name, below or above)[0], value, "decimal")

    assert invoice.issue_date is not None
    signs = "|".join(re.escape(mark) for mark in MARKS[invoice.currency])
    marks = printed.find(rf"(?<![^\W\d])(?:{signs})(?![^\W\d])")

    def text(name: str, pattern: str, value: Any, kind: str = "string") -> Cell:
        return cell(must(name, printed.find(pattern))[0] if name in known else None, value, kind)

    fields = {
        "supplier_name": text("supplier_name", words(invoice.supplier_name), invoice.supplier_name),
        "supplier_tax_id": text(
            "supplier_tax_id", str(invoice.supplier_tax_id), invoice.supplier_tax_id
        ),
        "invoice_number": text("invoice_number", words(str(invoice.number)), invoice.number),
        "issue_date": text("issue_date", day(invoice.issue_date), invoice.issue_date, "date"),
        "currency": cell(marks[0] if marks else None, invoice.currency, "currency"),
        "subtotal": total("subtotal", invoice.subtotal),
        "tax_total": total("tax_total", invoice.tax_total),
        "total": total("total", invoice.total),
        "withholding_total": total("withholding_total", invoice.withholding),
        "payable_total": total("payable_total", invoice.payable),
    }
    return fields, rows


def plan() -> list[tuple[str, Scenario, tuple[str, str | None]]]:
    """Tasarım, durum ve kalite birbirinden bağımsız dağıtılır."""
    rng = Random(SEED)  # noqa: S311
    designs, kinds = [*DESIGNS, *REPEATED], list(KINDS)
    scenarios = list(SCENARIOS * 2)
    while True:
        for values in (designs, kinds, scenarios):
            rng.shuffle(values)
        chosen = list(zip(designs, scenarios, kinds, strict=True))
        if not any(
            (scenario.name == "cok-sayfali" and kind[0] != "pdf")
            or (scenario.discount and design in GROSS_LINES)
            for design, scenario, kind in chosen
        ):
            return chosen


def make_content(number: int, scenario: Scenario) -> tuple[Random, Invoice]:
    rng = Random(f"{SEED}/{number}")  # noqa: S311
    invoice = make_invoice(rng, scenario, "tr")
    prefix = "".join(rng.choices("ABCDEFGHKLMNPRSTUVYZ", k=3))
    return rng, replace(
        invoice,
        supplier_name=rng.choice(SUPPLIERS),
        buyer_name=rng.choice(BUYERS),
        number=f"{prefix}2026{rng.randint(1, 99_999):09d}",
        lines=tuple(replace(line, description=rng.choice(ITEMS)) for line in invoice.lines),
    )


def main(designs: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    documents = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["DOCFLOW_BROWSER"])
        context = browser.new_context(
            java_script_enabled=False, viewport={"width": 794, "height": 1123}
        )
        page = context.new_page()

        def refuse(route: Route) -> None:
            route.abort()

        page.route("**/*", refuse)
        for number, (design, scenario, (file_format, quality)) in enumerate(plan(), 1):
            source = checked(designs / f"{design}.xslt", DESIGNS[design]["sha256"])
            rng, invoice = make_content(number, scenario)
            content = render(page, html(source, rng, invoice))
            try:
                fields, rows = answers(Printed(content), invoice, shown(page, source, invoice))
            except ValueError as error:
                raise ValueError(f"{number} {design} {scenario.name}: {error}") from error
            pages = len(pypdfium2.PdfDocument(content))
            if quality is not None:
                settings = QUALITIES[quality]
                scanned = scan(content, settings, rng)
                if file_format != "pdf" and len(scanned) > 1:
                    raise ValueError(f"{number} {design}: görüntü tek sayfa olmalı")

                def moved(cells: dict[str, Cell], scanned: Any = scanned) -> dict[str, Cell]:
                    return {
                        name: item
                        if item.box is None or item.page is None
                        else replace(item, box=scanned[item.page - 1].move(item.box))
                        for name, item in cells.items()
                    }

                fields, rows = moved(fields), [moved(row) for row in rows]
                if file_format == "pdf":
                    content = to_pdf(scanned, settings)
                else:
                    encode = to_jpeg if file_format == "jpg" else to_png
                    content = encode(scanned[0].image, settings)
            name = f"{number:02d}-{design}-{scenario.name}.{file_format}"
            (target / name).write_bytes(content)
            documents.append(
                {
                    "file": name,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "quality": quality,
                    "layout": design,
                    "pages": pages,
                    "own_tax_id": invoice.buyer_tax_id,
                    "fields": {key: as_json(item) for key, item in fields.items()},
                    "tables": {
                        "line_items": [{k: as_json(c) for k, c in row.items()} for row in rows]
                    },
                }
            )
        browser.close()
    (target / THIRD_ANSWERS).write_text(dump({"documents": documents}), encoding="utf-8")
    print(f"{len(documents)} belge")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
