"""Belge türü setlerini bir kez üretir; sonuç dondurulmuştur (README.md).

DOCFLOW_BROWSER=... uv run python -m tests.document_types.build <klasör>
"""

from __future__ import annotations

import hashlib
import os
import sys
from datetime import date, timedelta
from html import escape
from pathlib import Path
from random import Random

import pypdfium2
from playwright.sync_api import Page, sync_playwright

from tests.exam.build import BUYERS, FONTS, ITEMS, LABELS, SUPPLIERS, Maker
from tests.exam.build_second import Second
from tests.samples.generate import dump
from tests.samples.invoices import Scenario
from tests.samples.scan import QUALITIES, scan, to_jpeg, to_pdf, to_png

from .contents import DEVELOPMENT, EXAM, NONE, PRICED, Content
from .documents import ANSWERS, INVOICE

COPIES = 3
KINDS: tuple[tuple[str, str | None], ...]
KINDS = (("pdf", None), ("pdf", "tarama"), ("jpg", "foto"), ("pdf", None), ("png", "temiz"))
# Boş başlık: belge türünü yalnızca etiketleri söyler.
TITLES = (
    *("İRSALİYELİ FATURA", "FATURA", "E-FATURA", "Satış Faturası", "INVOICE"),
    *("PERAKENDE SATIŞ FATURASI", "TEVKİFATLI FATURA", "İADE FATURASI", "FATURA SURETİ", ""),
)
SCENARIOS = (
    *(Scenario("sade", lines=n) for n in (1, 3, 5)),
    Scenario("iskonto", discount=True, lines=4),
    Scenario("tevkifat", withholding="5/10", lines=2),
    Scenario("doviz", currency="USD", lines=3),
)
CSS = (
    "h1{text-align:center;font-size:20pt}.meta{text-align:right}",
    "h1{font-size:13pt;float:right;margin:0}.meta{clear:both;border:1px solid #777;padding:6px}",
    "h1{background:#245;color:#fff;padding:8px;font-size:17pt}.meta{columns:2}",
    "h1{font-size:11pt;font-weight:bold;margin:4px 0}.meta{margin:10px 0}",
)


class FirstInvoice(Maker):
    seed = 20270401
    vocabulary = LABELS


class SecondInvoice(Second):
    seed = 20270402


class Other:
    """Fatura olmayan bir belge: bir içerik, rastgele görünüm, taraf ve sayılar."""

    def __init__(self, seed: str, content: Content, copy: int) -> None:
        self.rng = Random(seed)  # noqa: S311
        self.content = content
        self.title = content.titles[copy % len(content.titles)]
        self.style = CSS[self.rng.randrange(len(CSS))]

    def amount(self, value: float) -> str:
        text = f"{value:,.2f}"
        if self.content.language == "en":
            return f"${text}"
        return text.translate(str.maketrans(",.", ".,")) + " TL"

    def fill(self, text: str) -> str:
        rng = self.rng
        while "{" in text:
            day = date(2026, 1, 1) + timedelta(days=rng.randrange(360))
            number = f"{''.join(rng.choices('ABCDEKMN', k=3))}{rng.randint(10_000, 999_999)}"
            text = text.replace("{no}", number, 1)
            text = text.replace("{tarih}", f"{day:%d.%m.%Y}", 1)
            text = text.replace("{tutar}", self.amount(rng.uniform(500, 90_000)), 1)
        return escape(text)

    def table(self) -> tuple[str, float]:
        rng, content = self.rng, self.content
        if content.table == NONE:
            return "", rng.uniform(500, 50_000)
        head = "".join(f"<th>{escape(c)}</th>" for c in content.columns)
        rows, total = [], 0.0
        for index in range(rng.randint(2, 7)):
            count, price = rng.randint(1, 40), rng.uniform(10, 900)
            total += count * price
            cells = [str(index + 1), rng.choice(ITEMS), str(count)]
            if content.table == PRICED:
                cells = [rng.choice(ITEMS), str(count), self.amount(price)]
                cells += [self.amount(count * price)]
                if content.columns[1].startswith(("Fatura", "Invoice")):
                    cells[:2] = [self.fill("{tarih}"), self.fill("{no}")]
            cells = [str(index + 101)] * (len(content.columns) - len(cells)) + cells
            cells = cells[: len(content.columns)] if content.table == PRICED else cells
            rows.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>")
        return f"<table><tr>{head}</tr>{''.join(rows)}</table>", total

    def html(self) -> str:
        rng, content = self.rng, self.content
        name = f"<div><b>{escape(rng.choice(SUPPLIERS))}</b><br>Örnek Mah. No 3 Ankara</div>"
        other = f"<div>{escape(rng.choice(BUYERS))}<br>Sınama Cad. No 8 İzmir</div>"
        word = "Konu" if content.language == "tr" else "Subject"
        title = f"<h1>{escape(self.title)}</h1>"
        if content.subject:
            title = f"<p>{word}: {escape(self.title)}</p>"
        meta = "".join(f"<div>{self.fill(line)}</div>" for line in content.meta)
        table, total = self.table()
        sums = ""
        for label in content.totals:
            value = total if label == content.totals[0] else total * rng.uniform(0.1, 1.2)
            sums += f"<div>{escape(label)}: {self.amount(value)}</div>"
        body = "".join(f"<p>{self.fill(line)}</p>" for line in content.body)
        top = [name, title] if rng.random() < 0.6 else [title, name]
        middle = [other, f'<div class="meta">{meta}</div>']
        rest = [table, f'<div class="sums">{sums}</div>', body]
        if rng.random() < 0.3:
            rest = [body, table, f'<div class="sums">{sums}</div>']
        return (
            '<html><head><meta charset="utf-8"><style>@page{size:A4;margin:16mm}'
            f"body{{font-family:'{rng.choice(FONTS)}';font-size:{rng.choice((10, 11, 12))}pt}}"
            "table{width:100%;border-collapse:collapse;margin:14px 0}"
            "td,th{border-bottom:1px solid #999;padding:4px;text-align:left}"
            f".sums{{text-align:right}}{self.style}</style></head><body>"
            f"{''.join((*top, *middle, *rest))}</body></html>"
        )


def invoice_html(number: int) -> str:
    scenario = SCENARIOS[number % len(SCENARIOS)]
    maker = (FirstInvoice if number % 2 else SecondInvoice)(number, scenario)
    maker.labels["title"] = TITLES[(number // 2) % len(TITLES)]
    return maker.html()


def write(
    page: Page, folder: Path, name: str, kind: str, html: str, number: int
) -> dict[str, object]:
    page.set_content(html)
    page.evaluate("document.fonts.ready")
    content = page.pdf(prefer_css_page_size=True, print_background=True)
    return save(folder, name, kind, content, number)


def save(
    folder: Path, name: str, kind: str, content: bytes, number: int, turned: int = 0
) -> dict[str, object]:
    """`turned`: yan çekilmiş görüntünün derecesi."""
    file_format, quality = KINDS[number % len(KINDS)]
    with pypdfium2.PdfDocument(content) as document:
        pages = len(document)
    if quality is not None:
        scanned = scan(content, QUALITIES[quality], Random(name))  # noqa: S311
        if file_format == "pdf":
            content = to_pdf(scanned, QUALITIES[quality])
        else:
            encode = to_jpeg if file_format == "jpg" else to_png
            image = scanned[0].image.rotate(turned, expand=True)
            content = encode(image, QUALITIES[quality])
    file = f"{name}.{file_format}"
    (folder / file).write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    answer = {"file": file, "sha256": digest, "quality": quality, "kind": kind, "pages": pages}
    return answer | ({"turned": turned} if turned else {})


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["DOCFLOW_BROWSER"])
        page = browser.new_page()
        page.emulate_media(media="print")
        for name, contents, invoices in (("tur", DEVELOPMENT, 0), ("tur-sinav", EXAM, 20)):
            folder = Path(sys.argv[1]) / name
            folder.mkdir(parents=True)
            documents = []
            for number in range(len(contents) * COPIES):
                content = contents[number % len(contents)]
                other = Other(f"{name}/{number}", content, number // len(contents))
                kind = content.kind
                file = f"d{number:02d}"
                documents.append(write(page, folder, file, kind, other.html(), number))
            for number in range(invoices):
                html = invoice_html(number)
                documents.append(write(page, folder, f"f{number:02d}", INVOICE, html, number))
            (folder / ANSWERS[name]).write_text(dump({"documents": documents}), encoding="utf-8")
            print(f"{name}: {len(documents)} belge")
        browser.close()


if __name__ == "__main__":
    main()
