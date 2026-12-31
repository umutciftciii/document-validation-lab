"""Altı fatura görünümü. Yazılan her cevabın sayfadaki yeri çizilirken kaydedilir."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import reportlab
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .invoices import NOT_APPLICABLE, NOT_FOUND, Invoice

WIDTH, HEIGHT = 595.0, 842.0  # A4, punto
MARGIN = 40.0
BOTTOM = HEIGHT - 60
FOOTER = "SENTETİK TEST BELGESİ - MALİ DEĞERİ YOKTUR / SYNTHETIC TEST DOCUMENT"
MONTHS = (
    [
        "Ocak",
        "Şubat",
        "Mart",
        "Nisan",
        "Mayıs",
        "Haziran",
        "Temmuz",
        "Ağustos",
        "Eylül",
        "Ekim",
        "Kasım",
        "Aralık",
    ],
    [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
)

# Vera, reportlab ile gelir ve Türkçe harfleri içerir; sistem yazı tipine bağımlılık olmaz.
for _name, _file in (("Vera", "Vera.ttf"), ("Vera-Bold", "VeraBd.ttf")):
    pdfmetrics.registerFont(TTFont(_name, Path(reportlab.__file__).parent / "fonts" / _file))

type Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Cell:
    """Beklenen değer. `box`: sol üstten, sayfa boyutuna oranlı (x0, y0, x1, y1)."""

    value: str | None
    value_type: str
    raw: str | None = None
    missing_reason: str | None = None
    page: int | None = None
    box: Box | None = None
    accepted: tuple[str, ...] = ()  # aynı ölçüde doğru sayılan başka değerler


@dataclass(frozen=True)
class Layout:
    name: str
    language: str
    labels: dict[str, str]
    columns: tuple[tuple[str, float], ...]  # ad, genişlik oranı
    header: str = "left"  # satıcının yeri: left, right, center
    meta: str = "rows"  # rows, stacked, strip
    table: str = "grid"  # grid, zebra, plain
    totals: str = "right"  # right, left, across
    date_format: str = "dots"
    size: float = 8.5
    accent: str = "#1f3a5f"
    banner: bool = False


def format_number(value: Decimal, language: str, decimals: int = 2) -> str:
    text = f"{value:,.{decimals}f}"
    return text if language == "en" else text.translate(str.maketrans(",.", ".,"))


def format_quantity(value: Decimal, language: str) -> str:
    return format_number(value, language, max(0, -int(value.as_tuple().exponent)))


def format_date(value: date, style: str) -> str:
    match style:
        case "dots":
            return f"{value:%d.%m.%Y}"
        case "slashes":
            return f"{value:%d/%m/%Y}"
        case "dashes":
            return f"{value:%d-%m-%Y}"
        case "iso":
            return value.isoformat()
        case "words_tr" | "words_en":
            return f"{value.day} {MONTHS[style == 'words_en'][value.month - 1]} {value.year}"
    raise ValueError(style)


@dataclass
class Sheet:
    canvas: Canvas
    page: int = 1
    y: float = MARGIN

    def new_page(self) -> None:
        self.finish_page()
        self.canvas.showPage()
        self.page += 1
        self.y = MARGIN

    def finish_page(self) -> None:
        self.text(WIDTH / 2, HEIGHT - 28, FOOTER, 6, align="center")
        self.text(WIDTH - MARGIN, HEIGHT - 28, str(self.page), 6, align="right")

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float,
        *,
        bold: bool = False,
        align: str = "left",
        color: str = "#111111",
    ) -> Box:
        """`y` satırın üst kenarıdır; metnin oranlı kutusunu döner."""
        font = "Vera-Bold" if bold else "Vera"
        width = pdfmetrics.stringWidth(value, font, size)
        left = x - {"left": 0.0, "center": width / 2, "right": width}[align]
        self.canvas.setFillColor(HexColor(color))
        self.canvas.setFont(font, size)
        self.canvas.drawString(left, HEIGHT - y - size, value)
        return (left / WIDTH, y / HEIGHT, (left + width) / WIDTH, (y + size * 1.25) / HEIGHT)

    def rectangle(self, x: float, y: float, width: float, height: float, fill: str) -> None:
        self.canvas.setFillColor(HexColor(fill))
        self.canvas.rect(x, HEIGHT - y - height, width, height, stroke=0, fill=1)

    def line(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.canvas.setStrokeColor(HexColor("#888888"))
        self.canvas.setLineWidth(0.5)
        self.canvas.line(x0, HEIGHT - y0, x1, HEIGHT - y1)


@dataclass
class Rendered:
    pdf: bytes
    pages: int
    fields: dict[str, Cell] = field(default_factory=dict)
    rows: list[dict[str, Cell]] = field(default_factory=list)


def join(boxes: Sequence[Box]) -> Box:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return (min(x0), min(y0), max(x1), max(y1))


def wrap(text: str, width: float, size: float) -> list[str]:
    lines = [""]
    for word in text.split():
        candidate = f"{lines[-1]} {word}".strip()
        if lines[-1] and pdfmetrics.stringWidth(candidate, "Vera", size) > width:
            lines.append(word)
        else:
            lines[-1] = candidate
    return lines


class Renderer:
    def __init__(self, invoice: Invoice, layout: Layout) -> None:
        self.invoice = invoice
        self.layout = layout
        self.buffer = io.BytesIO()
        # invariant: dosyaya oluşturma zamanı ve rastgele kimlik yazılmaz.
        self.sheet = Sheet(Canvas(self.buffer, pagesize=(WIDTH, HEIGHT), invariant=1))
        self.fields: dict[str, Cell] = {}
        self.rows: list[dict[str, Cell]] = []
        self.symbol = "TL" if invoice.currency == "TRY" else invoice.currency

    def render(self) -> Rendered:
        self.header()
        self.meta()
        self.buyer()
        self.table()
        self.totals()
        self.notes()
        self.sheet.finish_page()
        self.sheet.canvas.save()
        if self.invoice.withholding is None:
            self.fields["withholding_total"] = Cell(None, "decimal", missing_reason=NOT_APPLICABLE)
        for name, kind in (
            ("supplier_tax_id", "string"),
            ("invoice_number", "string"),
            ("issue_date", "date"),
        ):
            self.fields.setdefault(name, Cell(None, kind, missing_reason=NOT_FOUND))
        return Rendered(self.buffer.getvalue(), self.sheet.page, self.fields, self.rows)

    def found(self, name: str, kind: str, value: str, raw: str, box: Box) -> None:
        self.fields[name] = Cell(value, kind, raw, None, self.sheet.page, box)

    def labelled(
        self, x: float, y: float, label: str, value: str, size: float, align: str = "left"
    ) -> Box:
        """`etiket: değer` yazar, yalnızca değerin kutusunu döner."""
        if align == "right":
            box = self.sheet.text(x, y, value, size, align="right")
            self.sheet.text(box[0] * WIDTH - 3, y, f"{label}:", size, bold=True, align="right")
            return box
        end = self.sheet.text(x, y, f"{label}:", size, bold=True)[2] * WIDTH
        return self.sheet.text(end + 3, y, value, size)

    def header(self) -> None:
        sheet, layout, invoice = self.sheet, self.layout, self.invoice
        x, align = {
            "left": (MARGIN, "left"),
            "right": (WIDTH - MARGIN, "right"),
            "center": (WIDTH / 2, "center"),
        }[layout.header]
        color = layout.accent
        if layout.banner:
            sheet.rectangle(0, 0, WIDTH, 74, layout.accent)
            color = "#ffffff"
        name = sheet.text(x, 34, invoice.supplier_name, 13, bold=True, align=align, color=color)
        self.found("supplier_name", "string", invoice.supplier_name, invoice.supplier_name, name)
        title_x, title_align = (
            (MARGIN, "left") if layout.header == "right" else (WIDTH - MARGIN, "right")
        )
        title_y = 82.0 if layout.header == "center" else 34.0
        title = layout.labels["title"]
        sheet.text(title_x, title_y, title, 13, bold=True, align=title_align, color=color)

        address = {"tr": "Kurgu Mah. Deneme Sk. No: 1, Ankara", "en": "1 Example Street, Berlin"}
        y = 82.0
        sheet.text(x, y, address[invoice.language], layout.size, align=align)
        if invoice.supplier_tax_id is not None:
            value = invoice.supplier_tax_id
            label = layout.labels["tax_id"]
            if align == "center":
                box = sheet.text(x, y + 14, value, layout.size, align="center")
                left = box[0] * WIDTH - 3
                sheet.text(left, y + 14, f"{label}:", layout.size, bold=True, align="right")
            else:
                box = self.labelled(x, y + 14, label, value, layout.size, align)
            self.found("supplier_tax_id", "string", value, value, box)
        sheet.y = 124

    def meta(self) -> None:
        sheet, layout, invoice = self.sheet, self.layout, self.invoice
        entries: list[tuple[str | None, str, str, str]] = []
        if invoice.number is not None:
            entries.append(
                ("invoice_number", layout.labels["number"], invoice.number, invoice.number)
            )
        if invoice.issue_date is not None:
            shown = format_date(invoice.issue_date, layout.date_format)
            entries.append(
                ("issue_date", layout.labels["date"], shown, invoice.issue_date.isoformat())
            )
        # Çeldiriciler: fatura numarası veya tarihi sanılabilecek değerler.
        entries.append((None, layout.labels["order"], "SIP-77120", ""))
        entries.append((None, layout.labels["due"], format_date(date(2027, 2, 1), "dots"), ""))
        size, step = layout.size, (WIDTH - 2 * MARGIN) / 4
        for index, (name, label, shown, value) in enumerate(entries):
            if layout.meta == "rows":
                y = sheet.y + index * (size + 5)
                box = self.labelled(WIDTH / 2 + 60, y, label, shown, size)
            else:
                x = MARGIN + index * step
                sheet.text(x, sheet.y, label, size - 1, color="#555555")
                box = sheet.text(x, sheet.y + size + 3, shown, size, bold=True)
            if name is not None:
                self.found(name, "date" if name == "issue_date" else "string", value, shown, box)
        if layout.meta != "rows":
            sheet.y += 2 * size + 18

    def buyer(self) -> None:
        sheet, layout, invoice = self.sheet, self.layout, self.invoice
        size = layout.size
        sheet.text(MARGIN, sheet.y, layout.labels["buyer"], size, bold=True, color=layout.accent)
        sheet.text(MARGIN, sheet.y + size + 5, invoice.buyer_name, size)
        y = sheet.y + 2 * (size + 5)
        self.labelled(MARGIN, y, layout.labels["tax_id"], invoice.buyer_tax_id, size)
        sheet.y += 4 * (size + 5) + 14

    def table_header(self, edges: list[float], height: float) -> None:
        sheet, layout = self.sheet, self.layout
        filled = layout.table != "plain"
        if filled:
            sheet.rectangle(MARGIN, sheet.y, WIDTH - 2 * MARGIN, height, layout.accent)
        for (name, _), left, right in zip(layout.columns, edges, edges[1:], strict=False):
            numeric = name not in {"description", "index"}
            sheet.text(
                right - 4 if numeric else left + 4,
                sheet.y + 5,
                layout.labels[name],
                layout.size - 1,
                bold=True,
                align="right" if numeric else "left",
                color="#ffffff" if filled else "#111111",
            )
        sheet.y += height
        if not filled:
            sheet.line(MARGIN, sheet.y, WIDTH - MARGIN, sheet.y)

    def table(self) -> None:
        sheet, layout, invoice = self.sheet, self.layout, self.invoice
        usable, size = WIDTH - 2 * MARGIN, layout.size
        edges = [MARGIN]
        for _, share in layout.columns:
            edges.append(edges[-1] + share * usable)
        self.table_header(edges, size + 10)
        for number, line in enumerate(invoice.lines, start=1):
            texts = {
                "index": str(number),
                "quantity": format_quantity(line.quantity, invoice.language),
                "unit_price": format_number(line.unit_price, invoice.language),
                "discount": format_number(line.discount, invoice.language),
                "vat_rate": f"%{line.vat_rate}"
                if invoice.language == "tr"
                else f"{line.vat_rate}%",
                "line_total": format_number(line.total, invoice.language),
            }
            values = {
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "line_total": str(line.total),
            }
            width = dict(layout.columns)["description"] * usable - 8
            wrapped = wrap(line.description, width, size)
            height = len(wrapped) * (size + 3) + 6
            if sheet.y + height > BOTTOM:
                sheet.new_page()
                self.table_header(edges, size + 10)
            if layout.table == "zebra" and number % 2 == 0:
                sheet.rectangle(MARGIN, sheet.y, usable, height, "#eef2f6")
            row: dict[str, Cell] = {}
            for (name, _), left, right in zip(layout.columns, edges, edges[1:], strict=False):
                if name == "description":
                    boxes = [
                        sheet.text(left + 4, sheet.y + 4 + i * (size + 3), part, size)
                        for i, part in enumerate(wrapped)
                    ]
                    row[name] = Cell(
                        line.description, "string", line.description, None, sheet.page, join(boxes)
                    )
                    continue
                numeric = name != "index"
                box = sheet.text(
                    right - 4 if numeric else left + 4,
                    sheet.y + 4,
                    texts[name],
                    size,
                    align="right" if numeric else "left",
                )
                if name in values:
                    row[name] = Cell(values[name], "decimal", texts[name], None, sheet.page, box)
            self.rows.append(row)
            if layout.table == "grid":
                for edge in edges:
                    sheet.line(edge, sheet.y, edge, sheet.y + height)
                sheet.line(MARGIN, sheet.y + height, WIDTH - MARGIN, sheet.y + height)
            sheet.y += height
        sheet.y += 14

    def totals(self) -> None:
        sheet, layout, invoice = self.sheet, self.layout, self.invoice
        labels, language, size = layout.labels, invoice.language, layout.size
        entries: list[tuple[str | None, str, Decimal]] = []
        if invoice.discount:
            entries.append((None, labels["gross"], invoice.subtotal + invoice.discount))
            entries.append((None, labels["discount_total"], invoice.discount))
        entries.append(("subtotal", labels["subtotal"], invoice.subtotal))
        if len(invoice.taxes) > 1:
            for rate, amount in invoice.taxes:
                shown = f"%{rate}" if language == "tr" else f"{rate}%"
                entries.append((None, f"{labels['vat']} {shown}", amount))
        entries.append(("tax_total", labels["tax_total"], invoice.tax_total))
        entries.append(("total", labels["total"], invoice.total))
        if invoice.withholding is not None:
            label = f"{labels['withholding']} {invoice.withholding_ratio}"
            entries.append(("withholding_total", label, invoice.withholding))
        entries.append(("payable_total", labels["payable"], invoice.payable))

        across = layout.totals == "across"
        per_row, step = 3, (WIDTH - 2 * MARGIN) / 3
        needed = (len(entries) + per_row - 1) // per_row * 30 if across else len(entries) * 15
        if sheet.y + needed + (90 if invoice.qr else 30) > BOTTOM:
            sheet.new_page()
        top = sheet.y
        for index, (name, label, amount) in enumerate(entries):
            raw = format_number(amount, language)
            strong = name == "payable_total"
            if across:
                x = MARGIN + index % per_row * step
                y = top + index // per_row * 30
                sheet.text(x, y, label, size - 1, color="#555555")
                y += size + 2
                box = sheet.text(x, y, raw, size, bold=strong)
            else:
                y = top + index * 15
                left = MARGIN if layout.totals == "left" else WIDTH / 2 + 20
                sheet.text(left, y, label, size, bold=strong)
                right = left + WIDTH / 2 - 20 - MARGIN - 28
                box = sheet.text(right, y, raw, size, bold=strong, align="right")
            unit = sheet.text(box[2] * WIDTH + 4, y, self.symbol, size, bold=strong)
            if name is not None:
                self.found(name, "decimal", str(amount), raw, box)
            if name == "payable_total":
                self.found("currency", "currency", invoice.currency, self.symbol, unit)
        if invoice.qr is not None:
            widget = QrCodeWidget(json.dumps(invoice.qr), barWidth=84, barHeight=84)
            drawing = Drawing(84, 84)
            drawing.add(widget)
            x = MARGIN if layout.totals != "left" else WIDTH - MARGIN - 84
            renderPDF.draw(drawing, sheet.canvas, x, HEIGHT - top - 84)
        sheet.y = top + max(needed, 90 if invoice.qr else 0) + 14

    def notes(self) -> None:
        # Çeldirici: denetim hanesi bilerek geçersiz bir IBAN.
        lines = ["IBAN: TR00 0000 0000 0000 0000 0000 00"]
        if self.invoice.note:
            lines.append(self.invoice.note)
        for text in lines:
            self.sheet.text(MARGIN, self.sheet.y, text, 7)
            self.sheet.y += 11


def turkish(**changes: str) -> dict[str, str]:
    return {
        "title": "FATURA",
        "tax_id": "VKN",
        "number": "Fatura No",
        "date": "Fatura Tarihi",
        "order": "Sipariş No",
        "due": "Vade Tarihi",
        "buyer": "SAYIN",
        "index": "Sıra",
        "description": "Mal / Hizmet",
        "quantity": "Miktar",
        "unit_price": "Birim Fiyat",
        "discount": "İskonto",
        "vat_rate": "KDV",
        "line_total": "Tutar",
        "gross": "Mal Hizmet Toplam Tutarı",
        "discount_total": "Toplam İskonto",
        "subtotal": "Vergi Hariç Tutar",
        "vat": "KDV",
        "tax_total": "Hesaplanan KDV",
        "total": "Vergiler Dahil Toplam",
        "withholding": "KDV Tevkifatı",
        "payable": "Ödenecek Tutar",
    } | changes


def english(**changes: str) -> dict[str, str]:
    return {
        "title": "INVOICE",
        "tax_id": "Tax ID",
        "number": "Invoice No.",
        "date": "Invoice Date",
        "order": "Purchase Order",
        "due": "Due Date",
        "buyer": "BILL TO",
        "index": "#",
        "description": "Description",
        "quantity": "Qty",
        "unit_price": "Unit Price",
        "discount": "Discount",
        "vat_rate": "VAT",
        "line_total": "Amount",
        "gross": "Gross Amount",
        "discount_total": "Total Discount",
        "subtotal": "Subtotal",
        "vat": "VAT",
        "tax_total": "Total VAT",
        "total": "Total incl. VAT",
        "withholding": "VAT withheld",
        "payable": "Amount Due",
    } | changes


LAYOUTS = {
    layout.name: layout
    for layout in (
        Layout(
            "klasik",
            "tr",
            turkish(),
            (
                ("index", 0.07),
                ("description", 0.33),
                ("quantity", 0.1),
                ("unit_price", 0.15),
                ("discount", 0.13),
                ("vat_rate", 0.07),
                ("line_total", 0.15),
            ),
        ),
        Layout(
            "bantli",
            "tr",
            turkish(
                title="e-ARŞİV FATURA",
                number="Belge No",
                date="Düzenleme Tarihi",
                buyer="ALICI",
                subtotal="Ara Toplam",
                tax_total="KDV Toplamı",
                total="Genel Toplam",
            ),
            (
                ("description", 0.4),
                ("unit_price", 0.16),
                ("quantity", 0.12),
                ("vat_rate", 0.1),
                ("line_total", 0.22),
            ),
            header="right",
            meta="strip",
            table="zebra",
            date_format="slashes",
            accent="#0b6e4f",
            banner=True,
        ),
        Layout(
            "sikisik",
            "tr",
            turkish(
                tax_id="Vergi No",
                number="Seri/Sıra No",
                date="Tarih",
                subtotal="KDV Matrahı",
                payable="Ödenecek",
            ),
            (
                ("quantity", 0.1),
                ("description", 0.42),
                ("unit_price", 0.14),
                ("discount", 0.14),
                ("line_total", 0.2),
            ),
            totals="left",
            date_format="dashes",
            size=7,
            accent="#444444",
        ),
        Layout(
            "english",
            "en",
            english(),
            (
                ("description", 0.42),
                ("quantity", 0.1),
                ("unit_price", 0.17),
                ("vat_rate", 0.09),
                ("line_total", 0.22),
            ),
            table="plain",
            date_format="words_en",
            size=9,
        ),
        # Son iki görünüm kör settedir: çıkarım kuralları bunlara bakılarak ayarlanmaz.
        Layout(
            "yatay",
            "tr",
            turkish(
                title="SATIŞ FATURASI",
                tax_id="V.K.N.",
                number="No",
                date="Tanzim Tarihi",
                buyer="MÜŞTERİ",
                description="Açıklama",
                quantity="Adet",
                unit_price="Fiyat",
                line_total="Satır Toplamı",
                subtotal="Net Tutar",
                tax_total="Toplam KDV",
                total="KDV Dahil Tutar",
                withholding="Tevkifat",
                payable="Tahsil Edilecek",
            ),
            (
                ("index", 0.06),
                ("description", 0.4),
                ("vat_rate", 0.08),
                ("quantity", 0.1),
                ("unit_price", 0.16),
                ("line_total", 0.2),
            ),
            header="center",
            meta="stacked",
            table="plain",
            totals="across",
            date_format="words_tr",
            accent="#7a1f1f",
        ),
        Layout(
            "minimal",
            "en",
            english(
                title="TAX INVOICE",
                tax_id="VAT Reg. No.",
                number="Reference",
                date="Issued",
                buyer="Customer",
                quantity="Units",
                unit_price="Rate",
                line_total="Net",
                subtotal="Net Total",
                tax_total="Tax",
                total="Gross Total",
                payable="Balance Due",
            ),
            (
                ("quantity", 0.1),
                ("description", 0.44),
                ("unit_price", 0.2),
                ("line_total", 0.26),
            ),
            header="right",
            meta="stacked",
            table="zebra",
            totals="left",
            date_format="iso",
            accent="#5b4b8a",
        ),
    )
}
BLIND = frozenset({"yatay", "minimal"})
