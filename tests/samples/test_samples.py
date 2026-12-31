"""Sentetik setin kendisi doğru mu? Yanlış cevap anahtarı, bütün ölçümleri yanlış yapar."""

from __future__ import annotations

import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pypdfium2
import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image

from .generate import PLAN, SEED, Sample, generate, make_sample, write
from .invoices import tax_id_check_digit

CONTRACTS = Path(__file__).resolve().parents[2] / "packages" / "contracts"
SPEC: dict[str, Any] = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
SCHEMA = json.loads((CONTRACTS / "schemas" / "invoice.v1.json").read_text(encoding="utf-8"))
SAMPLES = list(generate())
every_sample = pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: s.name)


def cells(expected: dict[str, Any]) -> list[dict[str, Any]]:
    rows = expected["tables"]["line_items"]
    return [*expected["fields"].values(), *(cell for row in rows for cell in row.values())]


def test_set_covers_the_planned_cases() -> None:
    expected = [sample.expected() for sample in SAMPLES]
    assert len(expected) == len({e["file"] for e in expected}) == 30
    assert len({e["layout"] for e in expected}) == 6
    assert {e["language"] for e in expected} == {"tr", "en"}
    assert {e["mime_type"] for e in expected} == {"application/pdf", "image/jpeg", "image/png"}
    assert sum(e["text_layer"] for e in expected) >= 10
    assert sum(not e["text_layer"] for e in expected) >= 10
    assert sum(e["pages"] > 1 for e in expected) >= 2
    assert {reason for e in expected for reason in e["reasons"]} == {
        "TOTAL_MISMATCH",
        "PAYABLE_MISMATCH",
        "LINE_ITEMS_MISMATCH",
        "TAX_ID_INVALID",
        "QR_MISMATCH",
        "REQUIRED_FIELD_MISSING",
    }
    assert sum(s.invoice.withholding is not None for s in SAMPLES) >= 3
    assert sum(s.invoice.discount > 0 for s in SAMPLES) >= 3
    assert sum(len(s.invoice.taxes) > 1 for s in SAMPLES) >= 3
    blind = {e["layout"] for e in expected if e["set"] == "blind"}
    tuning = {e["layout"] for e in expected if e["set"] == "tuning"}
    assert blind
    assert blind.isdisjoint(tuning)


def test_same_seed_gives_identical_files(tmp_path: Path) -> None:
    for name in ("a", "b"):
        assert write(tmp_path / name) == 30
    first = {p.name: p.read_bytes() for p in (tmp_path / "a").iterdir()}
    second = {p.name: p.read_bytes() for p in (tmp_path / "b").iterdir()}
    assert len(first) == 61
    assert first == second
    other = make_sample(SEED + 1, 1, *PLAN[0])
    assert other.content != SAMPLES[0].content


@every_sample
def test_answers_match_contract(sample: Sample) -> None:
    expected = sample.expected()
    types = {f["name"]: f["type"] for f in SCHEMA["fields"]}
    assert {k: v["value_type"] for k, v in expected["fields"].items()} == types
    columns = {c["name"]: c["type"] for c in SCHEMA["tables"][0]["columns"]}
    assert expected["tables"]["line_items"]
    for row in expected["tables"]["line_items"]:
        assert {k: v["value_type"] for k, v in row.items()} == columns

    validator = Draft202012Validator(
        {"$ref": "#/components/schemas/ExtractedField", "components": SPEC["components"]},
        format_checker=FormatChecker(),
    )
    for cell in cells(expected):
        evidence = None
        if cell["value"] is not None:
            assert 1 <= cell["page"] <= expected["pages"]
            source = "text_layer" if expected["text_layer"] else "ocr"
            evidence = {"source": source, "page": cell["page"], "bbox": cell["bbox"]}
            evidence["excerpt"] = cell["raw_value"]
        field = {k: cell[k] for k in ("value", "value_type", "raw_value", "missing_reason")}
        field |= {"confidence": None, "evidence": evidence}
        field["validation"] = {"passed": True, "codes": []}
        validator.validate(field)


@every_sample
def test_reasons_follow_from_visible_values(sample: Sample) -> None:
    """Nedenler, üreticinin hesabından bağımsız olarak yalnızca görünen değerlerden bulunur."""
    expected = sample.expected()
    fields = expected["fields"]
    money = {k: Decimal(v["value"] or 0) for k, v in fields.items() if v["value_type"] == "decimal"}
    lines = sum(Decimal(r["line_total"]["value"]) for r in expected["tables"]["line_items"])
    supplier = fields["supplier_tax_id"]["value"]
    required = [f["name"] for f in SCHEMA["fields"] if f["required"]]
    qr = expected["qr"]
    found = {
        "TOTAL_MISMATCH": money["subtotal"] + money["tax_total"] != money["total"],
        "PAYABLE_MISMATCH": money["total"] - money["withholding_total"] != money["payable_total"],
        "LINE_ITEMS_MISMATCH": lines != money["subtotal"],
        "TAX_ID_INVALID": supplier is not None
        and tax_id_check_digit([int(d) for d in supplier]) != int(supplier[-1]),
        "REQUIRED_FIELD_MISSING": any(fields[name]["value"] is None for name in required),
        "QR_MISMATCH": qr is not None
        and (qr["no"], qr["vkntckn"], Decimal(qr["vergidahil"]), Decimal(qr["odenecek"]))
        != (fields["invoice_number"]["value"], supplier, money["total"], money["payable_total"]),
    }
    assert sorted(name for name, present in found.items() if present) == expected["reasons"]


@pytest.mark.parametrize(("number", "valid"), [("1234567890", True), ("1234567891", False)])
def test_tax_id_check_digit(number: str, valid: bool) -> None:
    digits = [int(d) for d in number]
    assert (tax_id_check_digit(digits) == digits[-1]) is valid


@every_sample
def test_tax_ids_are_in_the_reserved_looking_range(sample: Sample) -> None:
    assert sample.invoice.buyer_tax_id.startswith("0000")
    assert (sample.invoice.supplier_tax_id or "0000").startswith("0000")


@every_sample
def test_answers_are_where_the_label_says(sample: Sample) -> None:
    """Metin katmanında kutunun içindeki yazı okunur; taramada kutuda yazı izi aranır."""
    expected = sample.expected()
    if sample.format != "pdf":
        images = [Image.open(io.BytesIO(sample.content)).convert("L")]
    else:
        document = pypdfium2.PdfDocument(sample.content)
        assert len(document) == expected["pages"]
        texts = [page.get_textpage() for page in document]
        if expected["text_layer"]:
            for cell in cells(expected):
                if cell["value"] is None:
                    continue
                width, height = document[cell["page"] - 1].get_size()
                x0, y0, x1, y1 = cell["bbox"]
                text = texts[cell["page"] - 1].get_text_bounded(
                    x0 * width - 1, height - y1 * height - 1, x1 * width + 1, height - y0 * height
                )
                assert " ".join(text.split()) == cell["raw_value"]
            return
        assert all(text.count_chars() == 0 for text in texts), "taramada metin katmanı olmamalı"
        images = [page.render(scale=2, grayscale=True).to_pil() for page in document]
    for cell in cells(expected):
        if cell["value"] is None:
            continue
        image = images[cell["page"] - 1]
        x0, y0, x1, y1 = cell["bbox"]
        area = (x0 * image.width, y0 * image.height, x1 * image.width, y1 * image.height)
        darkest, lightest = image.crop(tuple(round(v) for v in area)).getextrema()
        assert lightest - darkest > 80, cell


@every_sample
def test_files_respect_upload_limits(sample: Sample) -> None:
    assert len(sample.content) < 15 * 1024 * 1024
    assert sample.pages <= 10
