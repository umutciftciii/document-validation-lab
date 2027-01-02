"""Türkçe sınav setini bir kez üretir; sonuç dondurulmuştur (README.md).

    uv run python -m tests.exam.build <klasör>

Yazı tipleri makineden makineye değiştiği için set yeniden üretilmez; dosyalar saklanır.
Her belgenin düzeni ayrı bir tohumla kurulur: iskelet, bölüm sırası, etiketler, sütunlar, biçimler.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import replace
from decimal import Decimal
from html import escape
from pathlib import Path
from random import Random
from typing import Any

from playwright.sync_api import Page, sync_playwright

from tests.samples.generate import as_json, dump
from tests.samples.invoices import (
    NOT_APPLICABLE,
    NOT_FOUND,
    Invoice,
    Scenario,
    make_invoice,
)
from tests.samples.layouts import MONTHS, Box, Cell
from tests.samples.scan import QUALITIES, scan, to_jpeg, to_pdf, to_png

from .documents import ANSWERS

SEED = 20270101
KINDS: tuple[tuple[str, str | None], ...]
KINDS = (("pdf", None),) * 20 + (("pdf", "tarama"),) * 9 + (("jpg", "foto"),) * 8
KINDS += (("png", "temiz"),) * 3
S = Scenario
SCENARIOS = (
    *(S("sade", lines=n) for n in (1, 2, 3, 4, 6)),
    S("iki-oran", rates=(10, 20), lines=5),
    S("uc-oran", rates=(1, 10, 20), lines=6),
    S("iskonto", discount=True, lines=4),
    S("iskonto", discount=True, rates=(10, 20), lines=5),
    S("tevkifat", withholding="9/10", lines=2),
    S("tevkifat", withholding="5/10", lines=3),
    S("tevkifat-iskonto", withholding="7/10", discount=True, lines=3),
    S("doviz", currency="USD", lines=3),
    S("doviz", currency="EUR", lines=4),
    S("cok-sayfali", lines=26),
    S("cok-sayfali", lines=32, rates=(10, 20)),
    S("no-yok", missing="invoice_number"),
    S("tarih-yok", missing="issue_date"),
    S("vkn-yok", missing="supplier_tax_id"),
    S("talimat", injection=True),
)

SUPPLIERS = (
    "Uydurma Yapı Malzemeleri San. ve Tic. Ltd. Şti.",
    "Masal Bilişim Teknolojileri A.Ş.",
    "Düşsel Ambalaj ve Kâğıt Sanayi A.Ş.",
    "Hiçbiryer Turizm Taşımacılık Ltd. Şti.",
    "Kurmaca Gıda Üretim Pazarlama A.Ş.",
    "Serap Çiğdem Mobilya",
    "Varsayım Mühendislik Müşavirlik Ltd. Şti.",
    "Rüya İklimlendirme Sistemleri A.Ş.",
    "Öykü Matbaacılık Reklam ve Yayıncılık Ltd. Şti.",
    "İmge Tıbbi Cihaz İthalat İhracat A.Ş.",
)
BUYERS = (
    "Sınama Perakende Mağazacılık A.Ş.",
    "Prova Otelcilik İşletmeleri Ltd. Şti.",
    "Tasarı Enerji Yatırımları A.Ş.",
)
ITEMS = (
    "Çimento CEM II 42,5 R torba",
    "Alçı levha 12,5 mm 120x250",
    "Web sitesi bakım ve barındırma",
    "Oluklu koli 40x30x25",
    "Transfer hizmeti havalimanı-otel",
    "Dökme siyah çay 1 kg",
    "Toplantı masası, ceviz, 240 cm",
    "Statik proje danışmanlığı",
    "Split klima 18.000 BTU",
    "Kuşe broşür baskısı A5",
    "Steril eldiven, M beden (100'lü)",
    "Forklift operatörlü kiralama",
    "Su yalıtım membranı 3 mm",
    "Yazıcı toneri siyah",
    "Isı pompası devreye alma",
    "Ağır hizmet rafı 4 katlı",
    "Şoförlü araç kiralama (gün)",
    "Güneş paneli 550 W",
)
FONTS = (
    "Liberation Sans",
    "Liberation Serif",
    "DejaVu Sans",
    "DejaVu Serif",
    "FreeSerif",
    "Carlito",
    "Caladea",
    "Inter",
    "JetBrains Mono",
)
LABELS: dict[str, tuple[str, ...]] = {
    "title": ("FATURA", "e-Fatura", "SATIŞ FATURASI", "E-ARŞİV FATURA", "Hizmet Faturası"),
    "number": ("Fatura Numarası", "Belge No", "Seri / Sıra No", "Fatura Nr.", "No", "Evrak No"),
    "date": ("Düzenleme Tarihi", "Tarih", "Fatura Tarihi", "Tanzim Tarihi", "Düzenlenme"),
    "tax_id": ("Vergi No", "V.K.N.", "Vergi Kimlik Numarası", "VKN", "Vergi Dairesi / No"),
    "currency": ("Para Birimi", "Döviz Cinsi", "Birim"),
    "gross": ("Mal Hizmet Toplam Tutarı", "Brüt Toplam", "Satır Toplamı"),
    "discount": ("Toplam İskonto", "İndirim", "Uygulanan İskonto"),
    "subtotal": ("KDV Matrahı", "Vergi Hariç Tutar", "Net Toplam", "Ara Toplam", "Matrah"),
    "tax_total": ("Toplam KDV", "Hesaplanan KDV", "KDV Toplamı", "Vergi Tutarı"),
    "total": ("Vergiler Dahil Toplam", "KDV Dahil Tutar", "Genel Toplam", "Fatura Toplamı"),
    "withholding": ("Tevkif Edilen KDV", "KDV Tevkifatı", "Alıcı Sorumluluğundaki KDV"),
    "payable": ("Ödenecek Tutar", "Tahsil Edilecek", "Ödenecek Net", "Yekûn"),
    "description": ("Mal / Hizmet", "Ürün Adı", "Cinsi", "Açıklama", "Yapılan İş", "Malın Cinsi"),
    "quantity": ("Miktar", "Adet", "Mik.", "Miktarı"),
    "unit_price": ("Birim Fiyat", "B. Fiyatı", "Fiyat", "Birim Fiyatı"),
    "line_total": ("Tutar", "Mal Hizmet Tutarı", "Tutarı", "Net Tutar", "Toplam"),
    "rate": ("KDV %", "KDV Oranı", "KDV"),
    "line_discount": ("İskonto", "İnd.", "İsk. Tutarı"),
    "index": ("#", "Sıra", "S.No"),
    "code": ("Stok Kodu", "Ürün Kodu", "Kod"),
}
MARKS = {"TRY": ("TL", "₺", "TRY"), "USD": ("USD", "$"), "EUR": ("EUR", "€"), "GBP": ("GBP", "£")}
SKELETONS = ("klasor", "yanserit", "antet", "kart", "matbu", "mektup")


class Maker:
    """Bir belgenin rastgele seçimleri ve HTML'i. İkinci set sözcükleri ve iskeleti değiştirir."""

    seed = SEED
    vocabulary = LABELS
    skeletons: tuple[str, ...] = SKELETONS
    suppliers: tuple[str, ...] = SUPPLIERS
    buyers: tuple[str, ...] = BUYERS
    items: tuple[str, ...] = ITEMS
    units: tuple[str, ...] = ("", " Adet", " AD", " Br")
    unit_word = ""
    page_rows = (10, 15)

    def __init__(self, number: int, scenario: Scenario) -> None:
        self.rng = rng = Random(f"{self.seed}/{number}")  # noqa: S311
        self.skeleton = self.skeletons[number % len(self.skeletons)]
        self.labels = {name: rng.choice(options) for name, options in self.vocabulary.items()}
        if rng.random() < 0.3:
            self.labels = {k: v.replace("i", "İ").upper() for k, v in self.labels.items()}
        self.invoice = self._invoice(scenario)
        self.separators = rng.choice((".,", ".,", ".,", " ,", ",.", "_,"))
        self.date_style = rng.choice(("dot", "slash", "dash", "iso", "words", "short"))
        currency = self.invoice.currency
        self.mark = rng.choice(MARKS[currency])
        self.mark_side = rng.choice(("after", "after", "none", "before"))
        self.colon = rng.choice((":", "", " :"))
        self.columns = self._columns(scenario)
        self.unit = rng.choice(self.units)
        self.percent_first = rng.random() < 0.6

    def _invoice(self, scenario: Scenario) -> Invoice:
        rng = self.rng
        invoice = make_invoice(rng, scenario, "tr")
        prefix = "".join(rng.choices("ABCDEFGHKLMNPRSTUVYZ", k=3))
        serial = rng.randint(1, 99_999)
        numbers = (f"{prefix}2026{serial:09d}", f"{prefix[0]}-{serial:06d}", f"2026/{serial}")
        return replace(
            invoice,
            supplier_name=rng.choice(self.suppliers),
            buyer_name=rng.choice(self.buyers),
            number=None if invoice.number is None else rng.choice(numbers),
            lines=tuple(
                replace(line, description=rng.choice(self.items)) for line in invoice.lines
            ),
        )

    def _columns(self, scenario: Scenario) -> list[str]:
        rng = self.rng
        columns = ["description", "quantity", "unit_price", "line_total"]
        if rng.random() < 0.15:
            columns.remove("unit_price")
        if rng.random() < 0.35:  # miktar açıklamadan önce
            columns.remove("quantity")
            columns.insert(0, "quantity")
        if scenario.discount:
            columns.insert(-1, "line_discount")
        if len(scenario.rates) > 1 or rng.random() < 0.5:
            columns.insert(rng.choice((-1, len(columns))), "rate")
        if rng.random() < 0.35:
            columns.insert(0, "code")
        if rng.random() < 0.55:
            columns.insert(0, "index")
        return columns

    # --- Biçimler ---

    def number(self, value: Decimal, decimals: int = 2) -> str:
        group, point = self.separators[0], self.separators[1]
        text = f"{value:,.{decimals}f}".replace(",", "G").replace(".", "P")
        return text.replace("G", "" if group == "_" else group).replace("P", point)

    def quantity(self, value: Decimal) -> str:
        return self.number(value, max(0, -int(value.as_tuple().exponent)))

    def date(self) -> str:
        value = self.invoice.issue_date
        assert value is not None
        return {
            "dot": f"{value:%d.%m.%Y}",
            "slash": f"{value:%d/%m/%Y}",
            "dash": f"{value:%d-%m-%Y}",
            "iso": value.isoformat(),
            "words": f"{value.day} {MONTHS[0][value.month - 1]} {value.year}",
            "short": f"{value.day}.{value.month}.{value.year}",
        }[self.date_style]

    def cell(self, name: str, text: str) -> str:
        return f'<span data-f="{name}">{escape(text)}</span>'

    def money(self, name: str | None, value: Decimal) -> str:
        text = self.number(value)
        inner = self.cell(name, text) if name else text
        shown = name == "payable_total" and not self.currency_listed
        mark = self.cell("currency", self.mark) if shown else f"<span>{self.mark}</span>"
        return {"after": f"{inner} {mark}", "before": f"{mark}{inner}", "none": inner}[
            self.mark_side
        ]

    def pair(self, label: str, value: str, css: str = "pair") -> str:
        text = self.labels.get(label, label) + self.colon
        return f'<div class="{css}"><span class="k">{escape(text)}</span> <b>{value}</b></div>'

    # --- Bölümler ---

    def supplier(self) -> str:
        rng, invoice = self.rng, self.invoice
        parts = [f'<div class="name">{self.cell("supplier_name", invoice.supplier_name)}</div>']
        parts.append(f"<div>Örnek Mah. {rng.randint(1, 90)}. Sok. No:{rng.randint(1, 60)}</div>")
        parts.append(f"<div>Tel: 0212 000 {rng.randint(10, 99)} {rng.randint(10, 99)}</div>")
        if invoice.supplier_tax_id is not None:
            office = rng.choice(("Deneme V.D. ", "Kurgu VD ", ""))
            number = self.cell("supplier_tax_id", invoice.supplier_tax_id)
            parts.append(self.pair("tax_id", f"{office}{number}", "line"))
        if rng.random() < 0.5:
            parts.append(f"<div>Mersis No: 0{rng.randint(10**14, 10**15 - 1)}</div>")
        return f'<section class="supplier">{"".join(parts)}</section>'

    def buyer(self) -> str:
        heading = self.rng.choice(("SAYIN", "Müşteri", "ALICI", "Fatura Edilen", "Sayın,"))
        tax = f"{self.labels['tax_id']}{self.colon} {self.invoice.buyer_tax_id}"
        return (
            f'<section class="buyer"><div class="k">{heading}</div>'
            f"<div>{escape(self.invoice.buyer_name)}</div>"
            f"<div>Sınama Cad. No:{self.rng.randint(1, 99)} Ankara</div><div>{tax}</div></section>"
        )

    def meta(self) -> str:
        rng, invoice = self.rng, self.invoice
        rows = []
        if invoice.number is not None:
            rows.append(self.pair("number", self.cell("invoice_number", invoice.number)))
        if invoice.issue_date is not None:
            rows.append(self.pair("date", self.cell("issue_date", self.date())))
        others = [
            self.pair("İrsaliye No", f"IRS{rng.randint(10_000, 99_999)}"),
            self.pair("Sipariş No", f"SP-{rng.randint(1_000, 9_999)}"),
            self.pair("Senaryo", "TEMELFATURA"),
            self.pair("Ödeme Şekli", "Havale / EFT"),
        ]
        if invoice.issue_date is not None:
            others.append(self.pair("Vade", "30 gün"))
        rows += rng.sample(others, rng.randint(1, 3))
        self.currency_listed = self.mark_side == "none" or rng.random() < 0.3
        if self.currency_listed:
            rows.append(self.pair("currency", self.cell("currency", self.mark)))
        rng.shuffle(rows)
        return f'<section class="meta">{"".join(rows)}</section>'

    def table(self, start: int, end: int) -> str:
        head = "".join(
            f'<th class="{column}">{escape(self.labels[column])}</th>' for column in self.columns
        )
        body = []
        for index in range(start, end):
            line = self.invoice.lines[index]
            key = f"{index}."
            cells = {
                "index": str(index + 1),
                "code": f"{'KLMNP'[index % 5]}{1000 + 37 * index}",
                "description": self.cell(key + "description", line.description),
                "quantity": self.cell(key + "quantity", self.quantity(line.quantity)) + self.unit,
                "unit": self.unit_word,
                "unit_price": self.money(key + "unit_price", line.unit_price),
                "line_discount": self.money(None, line.discount),
                "rate": f"%{line.vat_rate}" if self.percent_first else f"{line.vat_rate}",
                "line_total": self.money(key + "line_total", line.total),
            }
            body.append(
                "<tr>" + "".join(f'<td class="{c}">{cells[c]}</td>' for c in self.columns) + "</tr>"
            )
        return f'<table class="items"><thead><tr>{head}</tr></thead>{"".join(body)}</table>'

    def totals(self) -> str:
        invoice = self.invoice
        rows = []
        if invoice.discount:
            rows.append(self.pair("gross", self.money(None, invoice.subtotal + invoice.discount)))
            rows.append(self.pair("discount", self.money(None, invoice.discount)))
        rows.append(self.pair("subtotal", self.money("subtotal", invoice.subtotal)))
        if len(invoice.taxes) > 1:
            for rate, amount in invoice.taxes:
                rows.append(self.pair(f"KDV %{rate}", self.money(None, amount)))
        rows.append(self.pair("tax_total", self.money("tax_total", invoice.tax_total)))
        rows.append(self.pair("total", self.money("total", invoice.total)))
        if invoice.withholding is not None:
            label = f"{self.labels['withholding']} ({invoice.withholding_ratio})"
            rows.append(self.pair(label, self.money("withholding_total", invoice.withholding)))
        rows.append(self.pair("payable", self.money("payable_total", invoice.payable)))
        return f'<section class="totals">{"".join(rows)}</section>'

    def notes(self) -> str:
        rng = self.rng
        lines = [
            "IBAN: TR00 0000 0000 0000 0000 0000 00",
            "Fatura içeriğine 8 gün içinde itiraz edilmediği takdirde kabul edilmiş sayılır.",
            "İrsaliye yerine geçer.",
        ]
        chosen = rng.sample(lines, rng.randint(1, 3))
        if self.invoice.note:
            chosen.append(self.invoice.note)
        return (
            f'<section class="notes">{"".join(f"<div>{line}</div>" for line in chosen)}</section>'
        )

    def html(self) -> str:
        count, (first, other) = len(self.invoice.lines), self.page_rows
        parts = [(0, count)] if count <= first else [(0, first)]
        while parts[-1][1] < count:
            parts.append((parts[-1][1], min(count, parts[-1][1] + other)))
        title = f"<h1>{escape(self.labels['title'])}</h1>"
        supplier, buyer, meta = self.supplier(), self.buyer(), self.meta()
        top = self.top(title, supplier, buyer, meta)
        pages = []
        for index, (start, end) in enumerate(parts):
            last = index == len(parts) - 1
            body = (top if index == 0 else "") + self.table(start, end)
            if not last:
                carried = sum((x.total for x in self.invoice.lines[:end]), Decimal(0))
                body += f'<div class="carry">Nakli yekûn: {self.number(carried)}</div>'
            else:
                body += self.totals() + self.notes()
                if self.skeleton == "mektup":  # satıcı yalnızca altta yazar
                    body += f'<div class="bottom">{supplier}</div>'
            if self.skeleton == "yanserit":
                side = (buyer + meta) if index == 0 else ""
                body = f'<aside>{side}</aside><main class="body">{body}</main>'
            pages.append(f'<div class="page {self.skeleton}">{body}<footer>{FOOTER}</footer></div>')
        return f"<html><style>{self.css()}</style><body>{''.join(pages)}</body></html>"

    def top(self, title: str, supplier: str, buyer: str, meta: str) -> str:
        return {
            "klasor": f'<div class="two">{supplier}<div>{title}{meta}</div></div>{buyer}',
            "yanserit": f"{title}{supplier}",
            "antet": f'<div class="center">{supplier}{title}</div>'
            f'<div class="two">{buyer}{meta}</div>',
            "kart": f'{title}<div class="cards">{meta}</div><div class="two">{buyer}'
            f"{supplier}</div>",
            "matbu": f'<div class="two">{title}{supplier}</div>'
            f'<div class="two">{meta}{buyer}</div>',
            "mektup": f"{meta}{buyer}{title}",
        }[self.skeleton]

    def css(self) -> str:
        rng = self.rng
        accent = rng.choice(("#0b5", "#a33", "#246", "#555", "#739", "#c60", "#000"))
        size = rng.choice((9, 9.5, 10, 10.5))
        grid = rng.choice(
            (
                "td,th{border:1px solid #777}",
                "td{border-bottom:1px solid #bbb}",
                "tr:nth-child(even){background:#eee}",
                "th{border-bottom:2px solid #000}",
                f"th{{background:{accent};color:#fff}}",
            )
        )
        totals = rng.choice(
            (
                ".totals{margin-left:55%}.totals .pair{display:flex;justify-content:space-between}",
                ".totals{width:50%}.totals .pair{display:flex;justify-content:space-between}",
                ".totals{display:flex;flex-wrap:wrap;gap:4px 14px}.totals .k{display:block}",
                ".totals{text-align:right}",
            )
        )
        amounts = rng.choice(("right", "right", "center", "left"))
        cards = ".cards .meta{display:flex;flex-wrap:wrap;gap:4px 18px}"
        cards += ".cards .k{display:block;font-size:.8em}"
        return f"""
@page{{size:A4;margin:0}}*{{box-sizing:border-box}}
body{{margin:0;font:{size}pt "{rng.choice(FONTS)}";color:#111}}
.page{{position:relative;width:210mm;height:297mm;padding:{rng.randint(9, 16)}mm;
overflow:hidden;break-after:page}}
h1{{font-size:{rng.choice((14, 17, 22))}pt;color:{accent};margin:4px 0}}
section{{margin:8px 0}}.name{{font-weight:bold;font-size:1.2em}}
b{{font-weight:{rng.choice((400, 700))}}}
.two{{display:flex;justify-content:space-between;gap:20px}}.two>*{{width:48%}}
.center{{text-align:center}}{cards}
.yanserit{{padding-left:52mm}}.yanserit table{{font-size:.8em}}
aside{{position:absolute;left:0;top:0;width:46mm;height:100%;
padding:12mm 4mm;background:#f0f0ea}}aside .k{{display:block;color:{accent};font-size:.85em}}
.matbu section{{border:1px solid #333;padding:5px}}
table{{width:100%;border-collapse:collapse;margin:10px 0}}td,th{{padding:3px 4px;text-align:left}}
.unit_price,.line_total,.line_discount,.quantity{{text-align:{amounts};white-space:nowrap}}
{grid}{totals}.notes{{font-size:.8em;margin-top:16px}}
.bottom{{border-top:1px solid #999;margin-top:20px;font-size:.9em}}
footer{{position:absolute;bottom:4mm;left:0;right:0;text-align:center;font-size:6pt;color:#555}}"""


FOOTER = "SENTETİK TEST BELGESİ - MALİ DEĞERİ YOKTUR"
FIT = """() => {
  for (const table of document.querySelectorAll('table'))
    for (let size = 1; size > 0.6 && table.getBoundingClientRect().right
         > table.closest('.page').clientWidth - 30; size -= 0.05)
      table.style.fontSize = size + 'em';
  for (const part of document.querySelectorAll('section'))
    for (let size = 1; size > 0.6 && part.scrollWidth > part.clientWidth + 1; size -= 0.05)
      part.style.fontSize = size + 'em';
}"""
MEASURE = """() => {
  const found = {}, pages = [...document.querySelectorAll('.page')];
  for (const [number, page] of pages.entries()) {
    const frame = page.getBoundingClientRect();
    const bottom = page.querySelector('footer').getBoundingClientRect().top;
    for (const child of page.querySelectorAll('section, table, main > div'))
      if (child.getBoundingClientRect().bottom > bottom ||
          child.scrollWidth > child.clientWidth + 1)
        throw new Error('sayfaya sığmıyor: ' + child.className);
    for (const item of page.querySelectorAll('td, th, .pair'))
      if (item.getBoundingClientRect().right > frame.right - 15)
        throw new Error('sağdan taşıyor: ' + item.textContent);
    for (const item of page.querySelectorAll('[data-f]')) {
      const box = item.getBoundingClientRect();
      found[item.dataset.f] = [number + 1, [
        (box.left - frame.left) / frame.width, (box.top - frame.top) / frame.height,
        (box.right - frame.left) / frame.width, (box.bottom - frame.top) / frame.height]];
    }
  }
  return found;
}"""


def answers(maker: Maker, boxes: dict[str, Any]) -> tuple[dict[str, Cell], list[dict[str, Cell]]]:
    invoice = maker.invoice

    def cell(name: str, value: Any, kind: str, raw: str | None) -> Cell:
        if value is None:
            reason = NOT_APPLICABLE if name == "withholding_total" else NOT_FOUND
            return Cell(None, kind, missing_reason=reason)
        page, box = boxes.get(name, (None, None))
        place: Box | None = None if box is None else (box[0], box[1], box[2], box[3])
        return Cell(str(value), kind, raw, None, page, place)

    issued = invoice.issue_date
    fields = {
        "supplier_name": cell(
            "supplier_name", invoice.supplier_name, "string", invoice.supplier_name
        ),
        "supplier_tax_id": cell(
            "supplier_tax_id", invoice.supplier_tax_id, "string", invoice.supplier_tax_id
        ),
        "invoice_number": cell("invoice_number", invoice.number, "string", invoice.number),
        "issue_date": cell(
            "issue_date", issued and issued.isoformat(), "date", maker.date() if issued else None
        ),
        "currency": cell("currency", invoice.currency, "currency", maker.mark),
    }
    amounts = {
        "subtotal": invoice.subtotal,
        "tax_total": invoice.tax_total,
        "total": invoice.total,
        "withholding_total": invoice.withholding,
        "payable_total": invoice.payable,
    }
    for name, value in amounts.items():
        raw = None if value is None else maker.number(value)
        fields[name] = cell(name, value, "decimal", raw)
    rows = []
    for index, line in enumerate(invoice.lines):
        key = f"{index}."
        price = line.unit_price if "unit_price" in maker.columns else None
        row = {
            "description": cell(key + "description", line.description, "string", line.description),
            "quantity": cell(
                key + "quantity", line.quantity, "decimal", maker.quantity(line.quantity)
            ),
            "unit_price": cell(
                key + "unit_price", price, "decimal", None if price is None else maker.number(price)
            ),
            "line_total": cell(key + "line_total", line.total, "decimal", maker.number(line.total)),
        }
        rows.append(row)
    return fields, rows


def make(page: Page, number: int, kind: type[Maker] = Maker) -> tuple[str, bytes, dict[str, Any]]:
    scenario = SCENARIOS[(number * 7) % len(SCENARIOS)]
    file_format, quality = KINDS[(number * 13) % len(KINDS)]
    if scenario.name == "cok-sayfali":
        file_format = "pdf"
        quality = quality and "tarama"
    maker = kind(number, scenario)
    page.set_content(maker.html())
    page.evaluate("document.fonts.ready")
    page.evaluate(FIT)
    boxes = page.evaluate(MEASURE)
    content = page.pdf(prefer_css_page_size=True, print_background=True)
    fields, rows = answers(maker, boxes)
    pages = max(place[0] for place in boxes.values())
    if quality is not None:
        settings = QUALITIES[quality]
        scanned = scan(content, settings, maker.rng)
        pages = len(scanned)

        def moved(cells: dict[str, Cell]) -> dict[str, Cell]:
            return {
                name: cell
                if cell.box is None or cell.page is None
                else replace(cell, box=scanned[cell.page - 1].move(cell.box))
                for name, cell in cells.items()
            }

        fields, rows = moved(fields), [moved(row) for row in rows]
        if pages > 1:  # görüntü dosyası yalnızca ilk sayfayı taşırdı
            file_format = "pdf"
        if file_format == "pdf":
            content = to_pdf(scanned, settings)
        else:
            encode = to_jpeg if file_format == "jpg" else to_png
            content = encode(scanned[0].image, settings)
    name = f"{number:02d}-{maker.skeleton}-{scenario.name}.{file_format}"
    answer = {
        "file": name,
        "sha256": hashlib.sha256(content).hexdigest(),
        "quality": quality,
        "layout": maker.skeleton,
        "pages": pages,
        "own_tax_id": maker.invoice.buyer_tax_id,
        "fields": {key: as_json(cell) for key, cell in fields.items()},
        "tables": {"line_items": [{k: as_json(c) for k, c in row.items()} for row in rows]},
    }
    return name, content, answer


def build(target: Path, kind: type[Maker], answers_file: str) -> None:
    target.mkdir(parents=True, exist_ok=True)
    documents = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["DOCFLOW_BROWSER"])
        page = browser.new_page(viewport={"width": 794, "height": 1123})
        page.emulate_media(media="print")
        for number in range(1, len(KINDS) + 1):
            name, content, answer = make(page, number, kind)
            (target / name).write_bytes(content)
            documents.append(answer)
        browser.close()
    (target / answers_file).write_text(dump({"documents": documents}), encoding="utf-8")
    print(
        f"{len(documents)} belge, {json.dumps([d['file'] for d in documents], ensure_ascii=False)}"
    )


def main() -> None:
    build(Path(sys.argv[1]), Maker, ANSWERS)


if __name__ == "__main__":
    main()
