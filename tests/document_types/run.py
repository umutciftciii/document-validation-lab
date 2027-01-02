"""Belge türünü tanıyan yöntemleri aynı belgelerde karşılaştırır (README.md).

    uv run python -m tests.document_types.run answer --sets tur turkce turkce-2
    uv run python -m tests.document_types.run report --sets tur turkce turkce-2

`answer` her belge için başlık yönteminin ve modelin yanıtını yazar, kaldığı yerden sürer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentText
from docflow_worker.layers.classification.local import (
    LocalClassifier,
    decided,
    judged,
    page_text,
)
from docflow_worker.layers.classification.mock import MockClassifier
from docflow_worker.layers.classification.title import title_type
from docflow_worker.layers.ocr.local import LocalOcr

from tests.exam.documents import ROOT
from tests.exam.run import download, wait_for
from tests.ocr_benchmark.run import percent, table

from .documents import FOREIGN, INVOICE, SETS, typed

type Answer = dict[str, Any]
METHODS: dict[str, Callable[[Answer], str | None]] = {
    "Sözcük geçiyor mu": lambda answer: answer["word"],
    "Başlık": lambda answer: answer["title"],
    "Model": lambda answer: answer["model"],
    "Başlık ve model": lambda answer: decided(
        DocumentText.model_validate(answer["text"]), answer["said"]
    ),
}


def answer(options: argparse.Namespace) -> None:
    ocr = LocalOcr(options.ocr_models.resolve(), 200)
    wait_for(options.model_url)
    classifier = LocalClassifier(options.model_url)
    options.output.mkdir(parents=True, exist_ok=True)
    for name in options.sets:
        if name == FOREIGN:
            download(ROOT / FOREIGN)
        for document in typed(name):
            path = options.output / f"{name}-{document.name}.json"
            if path.exists():
                continue
            with TemporaryFile() as file:
                file.write(document.content)
                file.seek(0)
                digest = hashlib.sha256(document.content).digest()
                text = ocr.read(SourceFile(file, document.mime_type, digest, document.pages))
            started = time.perf_counter()
            result = {
                "name": document.name,
                "kind": document.kind,
                "group": document.group,
                "text": text.model_dump(),
                "word": MockClassifier().classify(text).document_type,
                "title": title_type(text),
                "said": (said := classifier.ask(page_text(text))),
                "model": judged(said),
                "seconds": round(time.perf_counter() - started, 1),
            }
            path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            print(name, document.name, result["title"], said, flush=True)


def summary(answers: Iterable[Answer], method: Callable[[Answer], str | None]) -> dict[str, Any]:
    counts = Counter(("invoice" if a["kind"] == INVOICE else "other", method(a)) for a in answers)
    scores = []
    for kind, opposite in (("invoice", "other"), ("other", "invoice")):
        right = counts[kind, kind]
        wrong = counts[opposite, kind]
        missed = counts[kind, opposite] + counts[kind, None]
        scores.append(2 * right / (2 * right + wrong + missed) if right else 0.0)
    return {"counts": counts, "macro_f1": sum(scores) / 2}


def mixed(answers: list[Answer]) -> bool:
    return len({a["kind"] == INVOICE for a in answers}) == 2


def row(title: str, answers: list[Answer], method: Callable[[Answer], str | None]) -> list[str]:
    result = summary(answers, method)
    counts = result["counts"]
    right = counts["invoice", "invoice"] + counts["other", "other"]
    return [
        title,
        f"{right}/{len(answers)} ({percent(right, len(answers))})",
        str(counts["invoice", "other"]),
        str(counts["other", "invoice"]),
        f"{counts['invoice', None]} + {counts['other', None]}",
        # Tek sınıflı sette makro F1 anlamsızdır.
        f"{result['macro_f1']:.3f}".replace(".", ",") if mixed(answers) else "yok",
    ]


def report(names: list[str], folder: Path) -> str:
    header = ["Yöntem", "Doğru", "Fatura reddedildi", "Başka belge fatura sanıldı"]
    header += ["Kararsız (fatura + başka)", "Makro F1"]
    loaded = {
        name: [
            json.loads((folder / f"{name}-{d.name}.json").read_text(encoding="utf-8"))
            for d in typed(name)
        ]
        for name in names
    }
    every = [a for answers in loaded.values() for a in answers]
    lines = ["## Tümü", ""]
    lines += table(header, [row(title, every, method) for title, method in METHODS.items()])
    chosen = METHODS["Başlık ve model"]
    lines += ["## Başlık ve model, sete göre", ""]
    lines += table(["Set", *header[1:]], [row(n, a, chosen) for n, a in loaded.items()])
    wrong = [
        [name, a["name"], a["kind"], a["group"], str(a["title"]), str(a["model"])]
        for name, answers in loaded.items()
        for a in answers
        if chosen(a) != ("invoice" if a["kind"] == INVOICE else "other")
    ]
    lines += ["## Doğru olmayanlar", ""]
    lines += table(["Set", "Belge", "Tür", "Kalite", "Başlık", "Model"], wrong)
    pace = sorted(a["seconds"] for a in every)
    lines.append(f"Süre: ortanca {pace[len(pace) // 2]} sn, en uzun {pace[-1]} sn")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("answer")
    ask.add_argument("--ocr-models", type=Path, default=Path("/models"))
    ask.add_argument("--model-url", default="http://127.0.0.1:8080")
    for command in (ask, commands.add_parser("report")):
        command.add_argument("--sets", nargs="+", choices=SETS, required=True)
        command.add_argument("--output", type=Path, default=Path("tur-sonuc"))
    options = parser.parse_args()
    if options.command == "answer":
        answer(options)
    else:
        print(report(options.sets, options.output))


if __name__ == "__main__":
    main()
