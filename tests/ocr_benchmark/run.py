"""Yerel OCR karşılaştırması.

    uv run python -m tests.ocr_benchmark.run --engines metin-katmani --output sonuc
    make ocr-benchmark        # bütün yöntemler, ölçüm imajında, ağ kapalı

Her yöntem ayrı süreçte çalışır; bellek ölçümü öbürlerinden etkilenmez.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentSchema, DocumentText

from tests.samples.generate import MIME, VERSION, Sample, generate
from tests.samples.layouts import BLIND

from .engines import ENGINES
from .rules import RuleExtractor
from .score import score

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "packages/contracts/schemas/invoice.v1.json"
HEADER = ("supplier_name", "supplier_tax_id", "invoice_number", "issue_date", "currency")
AMOUNTS = ("subtotal", "tax_total", "total", "withholding_total", "payable_total")
LINES = ("description", "quantity", "unit_price", "line_total")
KINDS = {None: "metin katmanlı PDF", "temiz": "temiz görüntü", "tarama": "tarama", "foto": "foto"}


def source(sample: Sample) -> SourceFile:
    digest = hashlib.sha256(sample.content).digest()
    file = TemporaryFile()  # noqa: SIM115 - yalıtılmış süreç gerçek dosya ister
    file.write(sample.content)
    file.seek(0)
    return SourceFile(file, MIME[sample.format], digest, sample.pages)


def read_all(engine: str, output: Path) -> None:
    """Yöntemin okuduğu metni ve ölçümleri yazar."""
    samples = list(generate())
    started = time.perf_counter()
    adapter = ENGINES[engine]()
    adapter.read(source(samples[4]))  # ısınma: ilk çağrının yüklemesi sayfa süresine girmez
    loading = time.perf_counter() - started
    documents = {}
    for sample in samples:
        started = time.perf_counter()
        text = adapter.read(source(sample))
        seconds = time.perf_counter() - started
        documents[sample.name] = {"seconds": seconds, "text": text.model_dump()}
    peak = sum(
        resource.getrusage(who).ru_maxrss
        for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    result = {
        "version": adapter.version,
        "machine": f"{platform.machine()}, {os.cpu_count()} çekirdek",
        "loading_seconds": loading,
        "peak_mb": peak // 1024,
        "documents": documents,
    }
    (output / f"{engine}.text.json").write_text(json.dumps(result, ensure_ascii=False))


def evaluate(engine: str, output: Path) -> dict[str, Any]:
    data = json.loads((output / f"{engine}.text.json").read_text())
    schema = DocumentSchema.model_validate_json(SCHEMA.read_text(encoding="utf-8"))
    documents = {}
    for sample in generate():
        measured = data["documents"][sample.name]
        text = DocumentText.model_validate(measured["text"])
        extraction = RuleExtractor().extract(text, schema)
        documents[sample.name] = score(sample, text, extraction, schema) | {
            "set": "blind" if sample.layout in BLIND else "tuning",
            "quality": sample.quality,
            "pages": sample.pages,
            "seconds": round(measured["seconds"], 3),
        }
    return {
        "version": data["version"],
        "machine": data["machine"],
        "loading_seconds": round(data["loading_seconds"], 1),
        "peak_mb": data["peak_mb"],
        "documents": documents,
    }


# --- Rapor ---


def percent(part: float, whole: float) -> str:
    return "-" if whole == 0 else f"%{100 * part / whole:.1f}".replace(".", ",")


def tally(documents: list[dict[str, Any]], names: tuple[str, ...]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for document in documents:
        for name in names:
            counts.update(document["cells"].get(name, {}))
    return counts


def right(documents: list[dict[str, Any]], names: tuple[str, ...]) -> str:
    counts = tally(documents, names)
    # Belgede olmayan değerin boş bırakılması başarı sayılmaz: hiçbir şey okumayan yöntem de yapar.
    return percent(counts["dogru"], counts["dogru"] + counts["eksik"] + counts["yanlis"])


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(row) + " |" for row in [header, *rows]]
    return [lines[0], "|" + "---|" * len(header), *lines[1:], ""]


def total(documents: list[dict[str, Any]], *path: str) -> int:
    def value(document: Any) -> int:
        for key in path:
            document = document[key]
        return int(document)

    return sum(map(value, documents))


def report(results: dict[str, Any]) -> str:
    fields, cells = HEADER + AMOUNTS, tuple(f"line_items.{name}" for name in LINES)
    machine = " / ".join(sorted({result["machine"] for result in results.values()}))
    lines = [
        "# Yerel OCR karşılaştırması",
        "",
        f"Set: sentetik v{VERSION}, 30 fatura. Makine: {machine}.",
        "Sonuçlar yalnızca bu sentetik set içindir; gerçek belgelerdeki doğruluğu göstermez.",
        "",
    ]
    for title, chosen in (("Ayar seti", "tuning"), ("Kör set", "blind")):
        lines += [f"## {title}", ""]
        rows = []
        for engine, result in results.items():
            documents = [d for d in result["documents"].values() if d["set"] == chosen]
            counts = tally(documents, fields + cells)
            expected = total(documents, "rows", "expected")
            matched = total(documents, "rows", "matched")
            rows.append(
                [
                    engine,
                    percent(total(documents, "exact"), len(documents)),
                    percent(total(documents, "fields_exact"), len(documents)),
                    percent(total(documents, "read", "read"), total(documents, "read", "expected")),
                    right(documents, HEADER),
                    right(documents, AMOUNTS),
                    percent(matched, expected),
                    str(total(documents, "rows", "found") - matched),
                    right(documents, cells),
                    str(counts["yanlis"]),
                    str(counts["uydurma"]),
                    percent(sum(d["valid"] for d in documents), len(documents)),
                    percent(total(documents, "without_evidence"), total(documents, "filled")),
                ]
            )
        header = [
            "Yöntem",
            "Tam doğru belge",
            "Alanları tam doğru belge",
            "Yerinde okunan değer",
            "Başlık alanları",
            "Tutarlar",
        ]
        header += ["Bulunan kalem", "Fazla kalem", "Kalem hücreleri", "Yanlış dolu", "Uydurma"]
        lines += table([*header, "Şemaya uygun JSON", "Kanıtsız dolu"], rows)
    lines += ["## Belge türüne göre, iki set birlikte", ""]
    rows = []
    for engine, result in results.items():
        for quality, kind in KINDS.items():
            documents = [d for d in result["documents"].values() if d["quality"] == quality]
            read = percent(total(documents, "read", "read"), total(documents, "read", "expected"))
            rows.append([engine, kind, read, right(documents, fields), right(documents, cells)])
    lines += table(["Yöntem", "Belge", "Yerinde okunan değer", "Alanlar", "Kalem hücreleri"], rows)
    lines += ["## Alan bazında doğru oranı, ayar seti", ""]
    tuning = {
        engine: [d for d in result["documents"].values() if d["set"] == "tuning"]
        for engine, result in results.items()
    }
    lines += table(
        ["Alan", *results],
        [[name, *(right(d, (name,)) for d in tuning.values())] for name in fields + cells],
    )
    lines += ["## Süre ve bellek", ""]
    rows = []
    for engine, result in results.items():
        every = list(result["documents"].values())
        pace = sorted(d["seconds"] / d["pages"] for d in every)
        rows.append(
            [
                engine,
                result["version"],
                f"{sum(d['seconds'] for d in every) / total(every, 'pages'):.2f} sn",
                f"{pace[-1]:.2f} sn",
                f"{result['loading_seconds']:.1f} sn",
                f"{result['peak_mb']} MB",
            ]
        )
    lines += table(
        ["Yöntem", "Sürüm", "Sayfa başına", "En yavaş belgede", "Açılış", "En yüksek bellek"], rows
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", nargs="+", choices=ENGINES, default=list(ENGINES))
    parser.add_argument("--output", type=Path, default=Path("ocr-sonuc"))
    parser.add_argument("--read", choices=ENGINES, help=argparse.SUPPRESS)
    parser.add_argument("--reuse", action="store_true", help="okunmuş metinleri yeniden puanla")
    parser.add_argument("--prepare", action="store_true", help="modelleri indir ve çık")
    options = parser.parse_args()
    if options.prepare:
        for engine in options.engines:
            print(ENGINES[engine]().version)
        return
    options.output.mkdir(parents=True, exist_ok=True)
    if options.read:
        read_all(options.read, options.output)
        return
    results = {}
    for engine in options.engines:
        if not options.reuse:
            command = [sys.executable, "-m", __spec__.name, "--read", engine]
            subprocess.run([*command, "--output", str(options.output)], check=True)  # noqa: S603
        results[engine] = evaluate(engine, options.output)
        print(f"{engine}: tamam", flush=True)
    summary = {"samples": VERSION, "engines": results}
    (options.output / "sonuc.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    text = report(results)
    (options.output / "rapor.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
