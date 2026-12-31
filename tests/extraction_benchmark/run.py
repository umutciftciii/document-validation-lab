"""Yerel çıkarım yöntemlerinin karşılaştırması: aynı belgeler, aynı okunmuş metin, aynı puanlama.

    uv run python -m tests.extraction_benchmark.run --text ocr-sonuc/urun-200dpi.text.json \
        --models modeller --output cikarim-sonuc

Metin, OCR karşılaştırmasının (`tests.ocr_benchmark.run`) ürün okuyucusuyla yazdığı dosyadır.
Yanıtlar saklanır; aynı soru ikinci kez sorulmaz, puanlama modelsiz yinelenebilir.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docflow_contracts.layers import ExtractorAdapter
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction
from docflow_worker.layers.extraction.grounding import ground
from docflow_worker.layers.extraction.hybrid import assemble
from docflow_worker.layers.extraction.reading import Reading

from tests.ocr_benchmark.rules import RuleExtractor
from tests.ocr_benchmark.run import AMOUNTS, HEADER, LINES, SCHEMA, percent, right, table, tally
from tests.ocr_benchmark.run import total as sum_of
from tests.ocr_benchmark.score import score
from tests.samples.generate import Sample, generate
from tests.samples.layouts import BLIND

from .layout import LayoutExtractor
from .models import Server, request, serve

PLAIN: dict[str, type[ExtractorAdapter]] = {
    "etiket-sozlugu": RuleExtractor,
    "duzen-aritmetik": LayoutExtractor,
}


@dataclass(frozen=True)
class Method:
    model: str
    style: str
    sees: str
    projector: str | None = None


MODELS = {
    "nuextract3": ("NuExtract3-Q4_K_M.gguf", "nuextract"),
    "qwen3.5-4b": ("Qwen3.5-4B-Q4_K_M.gguf", "genel"),
    "qwen3.5-2b": ("Qwen3.5-2B-Q4_K_M.gguf", "genel"),
}
METHODS = {
    f"{name}-{sees}": Method(file, style, sees)
    for name, (file, style) in MODELS.items()
    for sees in ("metin", "hibrit")
}
METHODS["nuextract3-goruntu"] = Method(
    *MODELS["nuextract3"], "görüntü", f"mmproj-{MODELS['nuextract3'][0]}"
)


class Answers:
    """Soru ve model dosyası aynıysa saklanan yanıt kullanılır."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder / "yanitlar"
        self._folder.mkdir(parents=True, exist_ok=True)

    def path(self, method: Method, body: dict[str, Any]) -> Path:
        key = json.dumps([method.model, body], sort_keys=True).encode()
        return self._folder / f"{hashlib.sha256(key).hexdigest()}.json"


def run_model(
    method: Method, samples: list[Sample], texts: dict[str, DocumentText], options: Any
) -> tuple[dict[str, dict[str, Any]], int | None]:
    schema = load_schema()
    answers = Answers(options.output)
    bodies = {
        s.name: request(method.style, method.sees, texts[s.name], s.content, schema)
        for s in samples
    }
    paths = {name: answers.path(method, body) for name, body in bodies.items()}
    waiting = [name for name, path in paths.items() if not path.exists()]
    memory = options.output / "yanitlar" / f"{method.model}-{method.projector is not None}.mb"
    projector = options.models / method.projector if method.projector else None
    with serve(options.models / method.model, projector) if waiting else nullcontext() as server:
        for name in waiting:
            assert isinstance(server, Server)
            paths[name].write_text(json.dumps(server.ask(bodies[name]), ensure_ascii=False))
            memory.write_text(str(server.peak_mb()))
            print(f"  {name}", flush=True)
    found = {name: json.loads(path.read_text()) for name, path in paths.items()}
    return found, int(memory.read_text()) if memory.exists() else None


def load_schema() -> DocumentSchema:
    return DocumentSchema.model_validate_json(SCHEMA.read_text(encoding="utf-8"))


def parse(answer: str) -> dict[str, Any] | None:
    try:
        value = json.loads(answer)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def evaluate(
    name: str, samples: list[Sample], texts: dict[str, DocumentText], options: Any
) -> dict[str, Any]:
    schema = load_schema()
    documents: dict[str, Any] = {}
    peak: int | None = None
    replies: dict[str, dict[str, Any]] = {}
    if name in METHODS:
        replies, peak = run_model(METHODS[name], samples, texts, options)
    for sample in samples:
        text = texts[sample.name]
        started = time.perf_counter()
        broken = False
        if name in PLAIN:
            extraction = PLAIN[name]().extract(text, schema)
        else:
            answer = parse(replies[sample.name]["answer"])
            broken = answer is None
            extraction = finish(METHODS[name], answer or {}, text, schema)
        seconds = time.perf_counter() - started
        if sample.name in replies:
            seconds += replies[sample.name]["seconds"]
        documents[sample.name] = score(sample, text, extraction, schema) | {
            "set": "blind" if sample.layout in BLIND else "tuning",
            "pages": sample.pages,
            "seconds": round(seconds, 2),
            "broken": broken,
        }
    return {"peak_mb": peak, "documents": documents}


def finish(
    method: Method, answer: dict[str, Any], text: DocumentText, schema: DocumentSchema
) -> Extraction:
    if method.sees == "hibrit":
        return assemble(answer, text, schema)
    return ground(answer, Reading(text), schema).extraction()


def report(results: dict[str, Any]) -> str:
    fields, cells = HEADER + AMOUNTS, tuple(f"line_items.{name}" for name in LINES)
    header = ["Yöntem", "Tam doğru belge", "Alanları tam doğru", "Başlık alanları", "Tutarlar"]
    header += ["Bulunan kalem", "Fazla kalem", "Kalem hücreleri", "Yanlış dolu", "Uydurma"]
    header += ["Okunamayan yanıt", "Belge başına (ortanca)", "En yavaş", "Model belleği"]
    lines = ["# Yerel çıkarım karşılaştırması", ""]
    for title, chosen in (("Ayar seti", "tuning"), ("Kör set", "blind")):
        rows = list(rows_of(results, chosen, fields, cells))
        if rows:
            lines += [f"## {title}", "", *table(header, rows)]
    return "\n".join(lines)


def rows_of(
    results: dict[str, Any], chosen: str, fields: tuple[str, ...], cells: tuple[str, ...]
) -> Iterator[list[str]]:
    for name, result in results.items():
        documents = [d for d in result["documents"].values() if d["set"] == chosen]
        if not documents:
            continue
        counts = tally(documents, fields + cells)
        matched = sum_of(documents, "rows", "matched")
        pace = sorted(d["seconds"] for d in documents)
        yield [
            name,
            f"{sum_of(documents, 'exact')}/{len(documents)}",
            f"{sum_of(documents, 'fields_exact')}/{len(documents)}",
            right(documents, HEADER),
            right(documents, AMOUNTS),
            percent(matched, sum_of(documents, "rows", "expected")),
            str(sum_of(documents, "rows", "found") - matched),
            right(documents, cells),
            str(counts["yanlis"]),
            str(counts["uydurma"]),
            str(sum_of(documents, "broken")),
            f"{pace[len(pace) // 2]:.1f} sn",
            f"{pace[-1]:.1f} sn",
            f"{result['peak_mb']} MB" if result["peak_mb"] else "-",
        ]


def main() -> None:
    parser = argparse.ArgumentParser()
    names = [*PLAIN, *METHODS]
    parser.add_argument("--text", type=Path, required=True)
    parser.add_argument("--models", type=Path, default=Path("modeller"))
    parser.add_argument("--output", type=Path, default=Path("cikarim-sonuc"))
    parser.add_argument("--methods", nargs="+", choices=names, default=names)
    parser.add_argument("--set", choices=("tuning", "blind", "all"), default="all")
    parser.add_argument("--only", nargs="+", help="yalnızca bu belgeler")
    parser.add_argument("--details", action="store_true", help="hatalı alanları da yaz")
    options = parser.parse_args()
    read = json.loads(options.text.read_text())["documents"]
    texts = {name: DocumentText.model_validate(item["text"]) for name, item in read.items()}
    samples = [
        sample
        for sample in generate()
        if options.set in ("all", "blind" if sample.layout in BLIND else "tuning")
        and (not options.only or sample.name in options.only)
    ]
    options.output.mkdir(parents=True, exist_ok=True)
    results = {}
    for name in options.methods:
        print(name, flush=True)
        results[name] = evaluate(name, samples, texts, options)
        if options.details:
            for document, item in results[name]["documents"].items():
                wrong = {k: c for k, c in item["cells"].items() if set(c) - {"dogru", "bos"}}
                print(f"  {document}: {'tam' if item['exact'] else wrong}", flush=True)
        text = report(results)
        (options.output / f"rapor-{options.set}.md").write_text(text, encoding="utf-8")
    (options.output / f"sonuc-{options.set}.json").write_text(json.dumps(results, indent=1))
    print(text)


if __name__ == "__main__":
    main()
