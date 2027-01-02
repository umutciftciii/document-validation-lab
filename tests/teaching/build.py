"""Belge tanıtma deney seti: aynı tasarımda farklı içerikli belgeler.

    uv run --with lxml==6.1.3 python -m tests.teaching.build <set> <tasarımlar> <klasör>

Her tasarımdan üç örnek (tanıtmak için) ve dört deneme belgesi çıkar. Denemelerin ikisi dijital,
biri tarama, biri fotoğraftır. Kişi, firma ve numaralar uydurmadır.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from random import Random
from typing import Any

from playwright.sync_api import Page, sync_playwright

from tests.exam import build_third as real
from tests.exam.documents import checked
from tests.samples.generate import as_json, dump
from tests.samples.invoices import NOT_FOUND, Scenario, make_invoice
from tests.samples.layouts import Cell
from tests.samples.scan import QUALITIES, ScannedPage, scan, to_jpeg, to_pdf

from .forms import FORMS, MEASURE, WAYBILLS, Filled

SETS = {
    "dev": {"irsaliye": ("a", "b"), "basvuru_formu": ("a", "b"), "invoice": ("007", "050")},
    "sinav": {"irsaliye": ("c", "d"), "basvuru_formu": ("c", "d"), "invoice": ("015", "021")},
    "sinav-2": {"irsaliye": ("e", "f"), "basvuru_formu": ("e", "f"), "invoice": ("029", "010")},
    "sinav-3": {"irsaliye": ("g", "h"), "basvuru_formu": ("g", "h"), "invoice": ("054", "087")},
}
SEEDS = {"dev": 20270110, "sinav": 20270111, "sinav-2": 20270112, "sinav-3": 20270113}
# Deneme belgeleri örneklerden sonra gelir.
KINDS: tuple[str | None, ...] = (None, None, "tarama", None, None, "tarama", "foto")
TEACH = 3
INVOICES = (
    Scenario("sade", lines=2),
    Scenario("iki-oran", rates=(10, 20), lines=4),
    Scenario("sade", lines=1),
    Scenario("sade", lines=3),
    Scenario("iki-oran", rates=(10, 20), lines=5),
    Scenario("sade", lines=4),
    Scenario("sade", lines=2),
)
type Answers = tuple[dict[str, Cell], dict[str, list[dict[str, Cell]]]]


def measured(filled: Filled, boxes: dict[str, Any]) -> Answers:
    def cell(key: str, kind: str) -> Cell:
        raw, value = filled.values[key]
        if raw is None:
            return Cell(None, kind, missing_reason=NOT_FOUND)
        page, *box = boxes[key]
        return Cell(value, kind, raw, None, page, (box[0], box[1], box[2], box[3]))

    fields = {item.name: cell(item.name, item.type) for item in filled.schema.fields}
    tables = {
        table.name: [
            {c.name: cell(f"{table.name}.{n}.{c.name}", c.type) for c in table.columns}
            for n in range(filled.rows)
        ]
        for table in filled.schema.tables
    }
    return fields, tables


def moved(item: Cell, scanned: list[ScannedPage]) -> Cell:
    if item.box is None or item.page is None:
        return item
    return replace(item, box=scanned[item.page - 1].move(item.box))


def own(make: Callable[[Random], Filled], page: Page, rng: Random) -> tuple[bytes, Answers]:
    filled = make(rng)
    page.set_content(filled.html)
    page.evaluate("document.fonts.ready")
    boxes = page.evaluate(MEASURE)
    content = page.pdf(prefer_css_page_size=True, print_background=True)
    return content, measured(filled, boxes)


def invoice(
    design: bytes, page: Page, rng: Random, number: int, seed: int
) -> tuple[bytes, Answers]:
    """Aynı tasarımı kullanan tek bir satıcının faturaları: satıcı sabit, içerik değişir."""
    scenario = INVOICES[number]
    seller = Random(f"{seed}/{hashlib.sha256(design).hexdigest()}")  # noqa: S311
    made = make_invoice(rng, scenario, "tr")
    made = replace(
        made,
        supplier_name=seller.choice(real.SUPPLIERS),
        supplier_tax_id=f"00{seller.randint(10**7, 10**8 - 1)}",
        buyer_name=rng.choice(real.BUYERS),
        number=f"{''.join(seller.choices('ABCDEFGHKLMNPRSTUVYZ', k=3))}2026"
        f"{rng.randint(1, 99_999):09d}",
        issue_date=date(2026, 1, 1) + timedelta(rng.randrange(360)),
        lines=tuple(replace(line, description=rng.choice(real.ITEMS)) for line in made.lines),
    )
    content = real.render(page, real.html(design, rng, made))
    fields, rows = real.answers(real.Printed(content), made, real.shown(page, design, made))
    return content, (fields, {"line_items": rows})


def main(name: str, designs: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    documents = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("DOCFLOW_BROWSER"))
        context = browser.new_context(
            java_script_enabled=False, viewport={"width": 794, "height": 1123}
        )
        page = context.new_page()
        page.route("**/*", lambda route: route.abort())
        for kind, chosen in SETS[name].items():
            for design in chosen:
                for number, quality in enumerate(KINDS):
                    rng = Random(f"{SEEDS[name]}/{kind}/{design}/{number}")  # noqa: S311
                    if kind == "invoice":
                        source = checked(designs / f"{design}.xslt", real.DESIGNS[design]["sha256"])
                        content, (fields, tables) = invoice(source, page, rng, number, SEEDS[name])
                    else:
                        makers = WAYBILLS if kind == "irsaliye" else FORMS
                        content, (fields, tables) = own(makers[design], page, rng)
                    suffix = "pdf"
                    if quality is not None:
                        settings = QUALITIES[quality]
                        scanned = scan(content, settings, rng)
                        fields = {key: moved(item, scanned) for key, item in fields.items()}
                        tables = {
                            key: [{k: moved(c, scanned) for k, c in row.items()} for row in rows]
                            for key, rows in tables.items()
                        }
                        if quality == "foto":
                            suffix, content = "jpg", to_jpeg(scanned[0].image, settings)
                            assert len(scanned) == 1
                        else:
                            content = to_pdf(scanned, settings)
                    file = f"{kind}-{design}-{number}.{suffix}"
                    (target / file).write_bytes(content)
                    documents.append(
                        {
                            "file": file,
                            "sha256": hashlib.sha256(content).hexdigest(),
                            "type": kind,
                            "design": design,
                            "teach": number < TEACH,
                            "quality": quality,
                            "fields": {key: as_json(item) for key, item in fields.items()},
                            "tables": {
                                key: [{k: as_json(c) for k, c in row.items()} for row in rows]
                                for key, rows in tables.items()
                            },
                        }
                    )
        browser.close()
    answers = Path(__file__).parent / f"cevaplar-{name}.json"
    answers.write_text(dump({"documents": documents}), encoding="utf-8")
    print(f"{len(documents)} belge")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
