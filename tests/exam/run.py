"""Sprint sınavı: ürünün okuyucusu ve çıkarıcısı, tanımadığı düzenlerde (README.md).

    uv run python -m tests.exam.run answer --set turkce --ocr-models modeller --model-url http://127.0.0.1:8080
    uv run python -m tests.exam.run report sinav-sonuc

`answer` yanıtları belge belge yazar ve kaldığı yerden sürer. Puanlama ayrıdır; belge yeniden
okunmaz.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.request
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

from docflow_contracts.layers import LayerUnavailable, SourceFile
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction, FieldValue, Page
from docflow_validation.basic import BasicValidator
from docflow_worker.layers.classification.local import LocalClassifier
from docflow_worker.layers.extraction.local import LocalExtractor
from docflow_worker.layers.ocr.local import LocalOcr

from tests.ocr_benchmark.run import AMOUNTS, HEADER, LINES, SCHEMA, percent, right, table, tally
from tests.ocr_benchmark.run import total as sum_of
from tests.ocr_benchmark.score import score

from .documents import (
    FAULTY,
    FOREIGN_MANIFEST,
    FOREIGN_URL,
    ExamDocument,
    checked,
    foreign,
    turkish,
)
from .documents import SETS as TURKISH_SETS

SETS = (*TURKISH_SETS, "yabanci")


def load_schema() -> DocumentSchema:
    return DocumentSchema.model_validate_json(SCHEMA.read_text(encoding="utf-8"))


def documents(name: str, folder: Path) -> Iterator[ExamDocument]:
    return foreign(folder) if name == "yabanci" else turkish(name)


def download(folder: Path) -> None:
    """Yabancı setin sabit sürümü. Özetler `documents.foreign` içinde denetlenir."""

    def fetch(name: str) -> None:
        path = folder / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            url = FOREIGN_URL + name
            with urllib.request.urlopen(url, timeout=60) as reply:  # noqa: S310 - sabit adres
                path.write_bytes(reply.read())

    fetch("manifest.json")
    manifest = json.loads(checked(folder / "manifest.json", FOREIGN_MANIFEST))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(fetch, (item["file"] for item in manifest["documents"])))


def wait_for(url: str) -> None:
    """Model birkaç saniyede belleğe yüklenir."""
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=5):  # noqa: S310 - yerel adres
                return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"model servisi yanıt vermiyor: {url}")


def answer(options: argparse.Namespace) -> None:
    schema = load_schema()
    ocr = LocalOcr(options.ocr_models.resolve(), 200)
    wait_for(options.model_url)
    extractor = LocalExtractor(options.model_url)
    classifier = LocalClassifier(options.model_url)
    if options.set == "yabanci":
        download(options.folder)
    index, count = map(int, options.shard.split("/"))
    options.output.mkdir(parents=True, exist_ok=True)
    for number, document in enumerate(documents(options.set, options.folder)):
        path = options.output / f"{options.set}-{number:03}.json"
        if number % count != index or path.exists():
            continue
        result: dict[str, Any] = {"name": document.name, "error": None, "text": None}
        started = time.perf_counter()
        extraction: Extraction | None = None
        try:
            with TemporaryFile() as file:
                file.write(document.content)
                file.seek(0)
                digest = hashlib.sha256(document.content).digest()
                source = SourceFile(file, document.mime_type, digest, document.pages)
                text = ocr.read(source)
            result |= {"text": text.model_dump(), "ocr_seconds": time.perf_counter() - started}
            result["document_type"] = classifier.classify(text).document_type
            extraction = extractor.extract(text, schema, own_ids(document))
        except LayerUnavailable:
            raise  # model servisi kapalıysa ölçüm durur; bu belgenin sonucu değildir
        except Exception as error:  # üründe de beklenmeyen hata işi düşürür
            result["error"] = f"{type(error).__name__}: {error}"
        result["seconds"] = time.perf_counter() - started
        result["extraction"] = extraction and extraction.model_dump()
        path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        print(f"{path.stem} {document.group} {result['seconds']:.0f} sn", flush=True)


def evaluate(name: str, folder: Path, output: Path) -> dict[str, dict[str, Any]]:
    schema = load_schema()
    nothing = Extraction(
        fields={f.name: FieldValue.missing("extraction_failed") for f in schema.fields},
        tables={t.name: [] for t in schema.tables},
    )
    results = {}
    for number, document in enumerate(documents(name, folder)):
        if name == "turkce-4" and document.name in FAULTY:
            continue
        data = json.loads((output / f"{name}-{number:03}.json").read_text(encoding="utf-8"))
        assert data["name"] == document.name
        blank = [Page(number=n + 1, source="ocr", words=[]) for n in range(document.pages)]
        text = DocumentText.model_validate(data["text"]) if data["text"] else None
        found = Extraction.model_validate(data["extraction"]) if data["extraction"] else nothing
        # İşlenemeyen belge ölçümden düşmez; bütün değerleri eksik sayılır.
        results[document.name] = score(
            document, text or DocumentText(pages=blank), found, schema
        ) | {
            "group": document.group,
            "pages": document.pages,
            "seconds": data["seconds"],
            "error": data["error"],
            "document_type": data.get("document_type"),
            "warnings": warnings(document, text, found, schema),
        }
    return results


def own_ids(document: ExamDocument) -> list[str]:
    return [document.own_tax_id] if document.own_tax_id else []


def warnings(
    document: ExamDocument, text: DocumentText | None, found: Extraction, schema: DocumentSchema
) -> list[str]:
    """Ürünün doğrulama kurallarının, inceleyen kişiye göstereceği nedenler."""
    codes = [code.text for page in text.pages for code in page.codes] if text else []
    result = BasicValidator().validate(found, schema, own_ids(document), codes)
    return [reason for reason in result.reasons if reason != "REVIEW_REQUIRED_BY_POLICY"]


def report(results: dict[str, dict[str, dict[str, Any]]]) -> str:
    lines = ["# Sınav sonucu", ""]
    fields, cells = HEADER + AMOUNTS, tuple(f"line_items.{name}" for name in LINES)
    for name, items in results.items():
        every = list(items.values())
        groups = {"tümü": every} | {
            group: [d for d in every if d["group"] == group]
            for group in sorted({d["group"] for d in every})
        }
        rows = [summary(group, chosen, fields, cells) for group, chosen in groups.items()]
        header = ["Belge", "Sayı", "Tam doğru belge", "Alanları tam doğru", "Başlık alanları"]
        header += ["Tutarlar", "Bulunan kalem", "Fazla kalem", "Kalem hücreleri", "Yanlış dolu"]
        header += ["Uydurma", "İşlenemeyen", "Belge başına (ortanca)", "En yavaş"]
        lines += [f"## {name}", "", *table(header, rows)]
        lines += table(
            ["Alan", "Doğru", "Yanlış", "Eksik", "Uydurma", "Belgede yok, boş bırakıldı"],
            [
                [field, *(str(counts[k]) for k in ("dogru", "yanlis", "eksik", "uydurma", "bos"))]
                for field in fields + cells
                if (counts := tally(every, (field,)))
            ],
        )
        lines += ["", *caught(every)]
    return "\n".join(lines)


def caught(every: list[dict[str, Any]]) -> list[str]:
    """Hatalı belge uyarı taşıyor mu? Uyarısız hata, inceleyen kişinin gözünden kaçabilir."""
    rows = [
        [
            name,
            str(len(chosen)),
            str(sum(bool(d["warnings"]) for d in chosen)),
            str(sum(not d["warnings"] for d in chosen)),
        ]
        for name, chosen in (
            ("Bütünüyle doğru", [d for d in every if d["exact"]]),
            ("Hatalı veya eksik", [d for d in every if not d["exact"]]),
        )
    ]
    reasons = Counter(reason for d in every for reason in d["warnings"])
    types = Counter(str(d["document_type"]) for d in every)
    return [
        *table(["Belge", "Sayı", "Uyarılı", "Uyarısız"], rows),
        *table(["Uyarı", "Belge"], [[k, str(n)] for k, n in reasons.most_common()]),
        *table(["Tanınan tür", "Belge"], [[k, str(n)] for k, n in types.most_common()]),
    ]


def summary(
    group: str, chosen: list[dict[str, Any]], fields: tuple[str, ...], cells: tuple[str, ...]
) -> list[str]:
    counts: Counter[str] = tally(chosen, fields + cells)
    matched = sum_of(chosen, "rows", "matched")
    pace = sorted(d["seconds"] for d in chosen)
    return [
        group,
        str(len(chosen)),
        *(
            f"{(count := sum_of(chosen, name))} ({percent(count, len(chosen))})"
            for name in ("exact", "fields_exact")
        ),
        right(chosen, HEADER),
        right(chosen, AMOUNTS),
        percent(matched, sum_of(chosen, "rows", "expected")),
        str(sum_of(chosen, "rows", "found") - matched),
        right(chosen, cells),
        str(counts["yanlis"]),
        str(counts["uydurma"]),
        str(sum(d["error"] is not None for d in chosen)),
        f"{pace[len(pace) // 2]:.0f} sn",
        f"{pace[-1]:.0f} sn",
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("answer")
    ask.add_argument("--set", choices=SETS, required=True)
    ask.add_argument("--ocr-models", type=Path, default=Path("/models"))
    ask.add_argument("--model-url", default="http://127.0.0.1:8080")
    ask.add_argument("--shard", default="0/1", help="sıra/toplam")
    show = commands.add_parser("report")
    show.add_argument("--sets", nargs="+", choices=SETS, default=list(SETS))
    for command in (ask, show):
        command.add_argument("--folder", type=Path, default=Path("exam/yabanci"))
        command.add_argument("--output", type=Path, default=Path("sinav-sonuc"))
    options = parser.parse_args()
    if options.command == "answer":
        answer(options)
        return
    if "yabanci" in options.sets:
        download(options.folder)
    results = {name: evaluate(name, options.folder, options.output) for name in options.sets}
    (options.output / "sonuc.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    text = report(results)
    (options.output / "rapor.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
