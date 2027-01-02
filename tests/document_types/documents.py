"""Belge türü setlerini okur. Kurallar: README.md."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.exam.documents import FOREIGN_MANIFEST, MIME, ROOT, checked, turkish

INVOICE = "fatura"
ANSWERS = {
    "tur": "cevaplar.json",
    "tur-sinav": "cevaplar-sinav.json",
    "tur-sinav-2": "cevaplar-sinav-2.json",
    "tur-sinav-3": "cevaplar-sinav-3.json",
}
INVOICES = ("turkce", "turkce-2", "turkce-3", "turkce-4", "turkce-5")  # tests/exam; hepsi fatura
FOREIGN = "yabanci"
SETS = (*ANSWERS, *INVOICES, FOREIGN)
# Birden çok faturanın tek dosyası ölçülmez: ürün bir dosyayı tek belge sayar.
FOREIGN_KINDS = {"invoice": INVOICE, "credit_note": "credit note", "statement": "statement"}


@dataclass(frozen=True)
class TypedDocument:
    name: str
    kind: str
    group: str
    content: bytes
    mime_type: str
    pages: int

    @property
    def document_type(self) -> str:
        return "invoice" if self.kind == INVOICE else "other"


def answers(name: str) -> list[dict[str, Any]]:
    text = (Path(__file__).parent / ANSWERS[name]).read_text(encoding="utf-8")
    documents: list[dict[str, Any]] = json.loads(text)["documents"]
    return documents


def typed(name: str) -> Iterator[TypedDocument]:
    if name in INVOICES:
        for invoice in turkish(name):
            yield TypedDocument(
                invoice.name,
                INVOICE,
                invoice.group,
                invoice.content,
                invoice.mime_type,
                invoice.pages,
            )
    elif name == FOREIGN:
        yield from foreign(ROOT / name)
    else:
        for item in answers(name):
            yield TypedDocument(
                item["file"],
                item["kind"],
                "yan " * ("turned" in item) + (item["quality"] or "metin katmanı"),
                checked(ROOT / name / item["file"], item["sha256"]),
                MIME[item["file"].rpartition(".")[2]],
                item["pages"],
            )


def foreign(folder: Path) -> Iterator[TypedDocument]:
    """`tests.exam.run` ile indirilen sabit sürüm."""
    for item in json.loads(checked(folder / "manifest.json", FOREIGN_MANIFEST))["documents"]:
        if item["kind"] in FOREIGN_KINDS:
            yield TypedDocument(
                item["doc_id"],
                FOREIGN_KINDS[item["kind"]],
                item["category"],
                checked(folder / item["file"], item["sha256"]),
                MIME[item["file"].rpartition(".")[2]],
                item["pages"],
            )
