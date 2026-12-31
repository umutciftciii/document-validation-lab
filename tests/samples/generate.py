"""Cevabı bilinen 30 sentetik fatura üretir.

    uv run python -m tests.samples.generate [klasör]

Her belge için dosyanın kendisi ve `<ad>.expected.json`, set için `manifest.json` yazılır.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from random import Random
from typing import Any

from . import others
from .invoices import Invoice, Scenario, make_invoice
from .layouts import BLIND, LAYOUTS, Cell, Renderer
from .scan import QUALITIES, scan, to_jpeg, to_pdf, to_png

SEED = 20261231
# İçerik değişirse artırılır; ölçüm raporları hangi seti kullandığını bununla yazar.
VERSION = 1

S = Scenario
# (görünüm, biçim, görüntü kalitesi, senaryo). Kalite yoksa belge metin katmanlı PDF'tir.
PLAN: tuple[tuple[str, str, str | None, Scenario], ...] = (
    ("klasik", "pdf", None, S("sade", qr=True)),
    ("klasik", "pdf", None, S("tevkifat", withholding="9/10", qr=True)),
    ("klasik", "pdf", "tarama", S("iskonto", discount=True, lines=4)),
    ("klasik", "pdf", None, S("karekod-farkli", fault="qr", qr=True)),
    ("klasik", "png", "temiz", S("cok-oranli", rates=(1, 10, 20), lines=6)),
    ("bantli", "pdf", None, S("cok-oranli", rates=(10, 20), lines=5)),
    ("bantli", "pdf", None, S("hatali-toplam", fault="total")),
    ("bantli", "pdf", "tarama", S("sade", qr=True)),
    ("bantli", "jpg", "foto", S("tevkifat", withholding="5/10", lines=2)),
    ("bantli", "pdf", None, S("uzun-aciklama", long_text=True, lines=4)),
    ("sikisik", "pdf", None, S("cok-sayfali", lines=90, discount=True, rates=(10, 20))),
    ("sikisik", "pdf", "tarama", S("fatura-no-yok", missing="invoice_number")),
    ("sikisik", "pdf", None, S("satir-toplami-farkli", fault="line", lines=5)),
    ("sikisik", "jpg", "foto", S("iskonto", discount=True, lines=5)),
    ("sikisik", "pdf", None, S("vkn-gecersiz", fault="tax_id")),
    ("english", "pdf", None, S("doviz", currency="EUR")),
    ("english", "pdf", None, S("talimat-enjeksiyonu", currency="USD", injection=True)),
    ("english", "pdf", "tarama", S("cok-sayfali", currency="EUR", lines=45, long_text=True)),
    ("english", "png", "temiz", S("cok-oranli", currency="GBP", rates=(10, 20), lines=4)),
    ("english", "pdf", None, S("vergisiz", currency="USD", rates=(0,))),
    ("yatay", "pdf", None, S("sade")),
    ("yatay", "pdf", None, S("tevkifat-iskonto", withholding="7/10", discount=True, lines=4)),
    ("yatay", "pdf", "tarama", S("hatali-odenecek", fault="payable", withholding="9/10")),
    ("yatay", "jpg", "foto", S("cok-oranli", rates=(1, 20), lines=4)),
    ("yatay", "pdf", None, S("vkn-yok", missing="supplier_tax_id")),
    ("minimal", "pdf", None, S("doviz", currency="USD", lines=5)),
    ("minimal", "pdf", "tarama", S("iskonto", currency="EUR", discount=True, lines=4)),
    ("minimal", "pdf", None, S("hatali-toplam", currency="GBP", fault="total")),
    ("minimal", "png", "temiz", S("talimat-enjeksiyonu", currency="EUR", injection=True)),
    ("minimal", "jpg", "foto", S("tarih-yok", currency="USD", missing="issue_date")),
)
MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}


@dataclass(frozen=True)
class Sample:
    name: str
    layout: str
    format: str
    quality: str | None
    content: bytes
    invoice: Invoice
    pages: int
    fields: dict[str, Cell]
    rows: list[dict[str, Cell]]

    @property
    def filename(self) -> str:
        return f"{self.name}.{self.format}"

    def expected(self) -> dict[str, Any]:
        return {
            "file": self.filename,
            "mime_type": MIME[self.format],
            "document_type": "invoice",
            "schema": {"name": "invoice", "version": 1},
            "set": "blind" if self.layout in BLIND else "tuning",
            "layout": self.layout,
            "language": self.invoice.language,
            "text_layer": self.quality is None,
            "quality": self.quality,
            "pages": self.pages,
            "fields": {name: as_json(cell) for name, cell in sorted(self.fields.items())},
            "tables": {
                "line_items": [
                    {name: as_json(cell) for name, cell in sorted(row.items())} for row in self.rows
                ]
            },
            "reasons": list(self.invoice.reasons),
            "qr": self.invoice.qr,
        }


def as_json(cell: Cell) -> dict[str, Any]:
    return {
        "value": cell.value,
        "value_type": cell.value_type,
        "raw_value": cell.raw,
        "missing_reason": cell.missing_reason,
        "page": cell.page,
        "bbox": None if cell.box is None else [round(edge, 4) for edge in cell.box],
    }


def make_sample(
    seed: int, number: int, layout: str, file_format: str, quality: str | None, scenario: Scenario
) -> Sample:
    # Her belgenin kendi tohumu var: birini değiştirmek diğerlerini etkilemez.
    rng = Random(f"{seed}/{number}")  # noqa: S311
    invoice = make_invoice(rng, scenario, LAYOUTS[layout].language)
    rendered = Renderer(invoice, LAYOUTS[layout]).render()
    content, fields, rows = rendered.pdf, rendered.fields, rendered.rows
    if quality is not None:
        settings = QUALITIES[quality]
        pages = scan(content, settings, rng)

        def moved(cells: dict[str, Cell]) -> dict[str, Cell]:
            return {
                name: cell
                if cell.box is None or cell.page is None
                else replace(cell, box=pages[cell.page - 1].move(cell.box))
                for name, cell in cells.items()
            }

        fields, rows = moved(fields), [moved(row) for row in rows]
        if file_format == "pdf":
            content = to_pdf(pages, settings)
        else:
            assert len(pages) == 1, "görüntü dosyası tek sayfadır"
            encode: Callable[..., bytes] = to_jpeg if file_format == "jpg" else to_png
            content = encode(pages[0].image, settings)
    return Sample(
        f"{number:02d}-{layout}-{scenario.name}",
        layout,
        file_format,
        quality,
        content,
        invoice,
        rendered.pages,
        fields,
        rows,
    )


def generate(seed: int = SEED) -> Iterator[Sample]:
    for number, row in enumerate(PLAN, start=1):
        yield make_sample(seed, number, *row)


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def write(folder: Path, seed: int = SEED) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for sample in generate(seed):
        expected = dump(sample.expected())
        (folder / sample.filename).write_bytes(sample.content)
        (folder / f"{sample.name}.expected.json").write_text(expected, encoding="utf-8")
        entries.append(
            {
                "file": sample.filename,
                "sha256": hashlib.sha256(sample.content).hexdigest(),
                "expected_sha256": hashlib.sha256(expected.encode()).hexdigest(),
            }
        )
    manifest = {"version": VERSION, "seed": seed, "documents": entries}
    (folder / "manifest.json").write_text(dump(manifest), encoding="utf-8")
    return len(entries)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "samples")
    print(f"{write(target)} belge: {target}")
    # Ölçüm kümesine girmez; desteklenmeyen belge akışını denemek içindir.
    (target / "diger").mkdir(exist_ok=True)
    (target / "diger" / others.NAME).write_bytes(others.make_waybill()[0])
