"""Sınav belgelerini okur. Ne zaman ve nasıl açılacağı: README.md."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.samples.layouts import Cell

ANSWERS = "cevaplar.json"
SECOND_ANSWERS = "cevaplar-2.json"
THIRD_ANSWERS = "cevaplar-3.json"
FOURTH_ANSWERS = "cevaplar-4.json"
FIFTH_ANSWERS = "cevaplar-5.json"
# Belgeler depoda değildir (README.md); cevaplar ve özetler buradadır.
ROOT = Path(__file__).resolve().parents[2] / "exam"
SETS = {
    "turkce": ANSWERS,
    "turkce-2": SECOND_ANSWERS,
    "turkce-3": THIRD_ANSWERS,
    "turkce-4": FOURTH_ANSWERS,
    "turkce-5": FIFTH_ANSWERS,
}
# Fotoğrafı yalnızca ilk sayfayı taşır, cevabında ikinci sayfadaki değerler de vardır. Üretim hatası
# ölçüm sırasında görüldü; set değiştirilmedi, iki belge puanlanmaz.
FAULTY = {"12-blok-sade.jpg", "18-cift-uc-oran.jpg"}
MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}

# InvoiceParser Pro, "Invoice Extraction Benchmark v1", CC BY 4.0. Depoya konmaz, sabit
# sürümünden indirilir; dosyaların özetleri bu bildirimdedir.
FOREIGN_URL = (
    "https://huggingface.co/datasets/drew-ipp/invoice-extraction-benchmark/resolve/"
    "446bab08662790cb39457792243bff5704373b95/corpus/v1/"
)
FOREIGN_MANIFEST = "85375e5740cfa68aa2133fe00bd7cda90857ccdc0905f92d9db26f6238a65958"
# Sonuca bakılmadan verilen karar: tek fatura olmayan dosya ve alacak dekontu kapsam dışıdır;
# el yazısı ayrı raporlanır (README.md).
FOREIGN_KIND = "invoice"
FOREIGN_FIELDS = {
    "vendor_name": ("supplier_name", "string"),
    "invoice_number": ("invoice_number", "string"),
    "invoice_date": ("issue_date", "date"),
    "currency": ("currency", "currency"),
    "subtotal": ("subtotal", "decimal"),
    "tax": ("tax_total", "decimal"),
    "total": ("total", "decimal"),
}


@dataclass(frozen=True)
class ExamDocument:
    name: str
    group: str
    content: bytes
    mime_type: str
    pages: int
    fields: dict[str, Cell]
    rows: list[dict[str, Cell]]
    own_tax_id: str | None = None  # kiracının, yani alıcının numarası


def checked(path: Path, digest: str) -> bytes:
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError(f"dosya dondurulan kopyadan farklı: {path.name}")
    return content


def cell(answer: dict[str, Any]) -> Cell:
    return Cell(
        answer["value"],
        answer["value_type"],
        answer["raw_value"],
        answer["missing_reason"],
        answer["page"],
        None if answer["bbox"] is None else tuple(answer["bbox"]),
    )


def cells(answers: dict[str, Any]) -> dict[str, Cell]:
    return {name: cell(answer) for name, answer in answers.items()}


def answers(name: str) -> list[dict[str, Any]]:
    text = (Path(__file__).parent / SETS[name]).read_text(encoding="utf-8")
    documents: list[dict[str, Any]] = json.loads(text)["documents"]
    return documents


def turkish(name: str) -> Iterator[ExamDocument]:
    for item in answers(name):
        yield ExamDocument(
            item["file"],
            item["quality"] or "metin katmanı",
            checked(ROOT / name / item["file"], item["sha256"]),
            MIME[item["file"].rpartition(".")[2]],
            item["pages"],
            cells(item["fields"]),
            [cells(row) for row in item["tables"]["line_items"]],
            item.get("own_tax_id"),
        )


def foreign(folder: Path) -> Iterator[ExamDocument]:
    """Cevap anahtarında konum yoktur; kalemde yalnızca açıklama ve tutar vardır."""
    for item in json.loads(checked(folder / "manifest.json", FOREIGN_MANIFEST))["documents"]:
        if item["kind"] != FOREIGN_KIND:
            continue
        expected = item["expected"]
        yield ExamDocument(
            item["doc_id"],
            item["category"],
            checked(folder / item["file"], item["sha256"]),
            MIME[item["file"].rpartition(".")[2]],
            item["pages"],
            {
                name: value(expected[key], kind)
                for key, (name, kind) in FOREIGN_FIELDS.items()
                if key in expected["scored"]
            },
            [
                {
                    "description": value(line["description"], "string"),
                    "line_total": value(line["amount"], "decimal", *line["alt_amounts"]),
                }
                for line in expected["lines"]
            ],
        )


def value(found: Any, kind: str, *others: Any) -> Cell:
    if found is None:
        return Cell(None, kind, missing_reason="not_found")
    return Cell(str(found), kind, accepted=tuple(map(str, others)))
