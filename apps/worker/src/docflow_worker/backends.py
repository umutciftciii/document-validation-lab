"""Ayardaki ada göre katman uygulaması seçer. Biri çalışmazsa ötekine sessizce geçilmez."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from docflow_contracts.layers import ClassifierAdapter, ExtractorAdapter, OcrAdapter, Validator
from docflow_core.settings import Settings
from docflow_validation.basic import BasicValidator

from docflow_worker.layers.classification.local import LocalClassifier
from docflow_worker.layers.classification.mock import MockClassifier
from docflow_worker.layers.extraction.local import LocalExtractor
from docflow_worker.layers.extraction.mock import MockExtractor
from docflow_worker.layers.ocr.local import LocalOcr
from docflow_worker.layers.ocr.mock import MockOcr

OCR: Mapping[str, Callable[[Settings], OcrAdapter]] = {
    "mock": lambda _: MockOcr(),
    "local": lambda settings: LocalOcr(settings.ocr_models, settings.ocr_dpi),
}
CLASSIFIERS: Mapping[str, Callable[[Settings], ClassifierAdapter]] = {
    "mock": lambda _: MockClassifier(),
    "local": lambda settings: LocalClassifier(settings.model_url),
}
EXTRACTORS: Mapping[str, Callable[[Settings], ExtractorAdapter]] = {
    "mock": lambda _: MockExtractor(),
    "local": lambda settings: LocalExtractor(settings.model_url),
}


@dataclass(frozen=True)
class Layers:
    ocr: OcrAdapter
    classifier: ClassifierAdapter
    extractor: ExtractorAdapter
    validator: Validator

    @property
    def versions(self) -> dict[str, str]:
        return {
            "ocr": self.ocr.version,
            "classifier": self.classifier.version,
            "extractor": self.extractor.version,
            "validator": self.validator.version,
        }


def make_layers(settings: Settings) -> Layers:
    """Bilinmeyen ad worker'ı açılışta durdurur."""
    return Layers(
        OCR[settings.ocr_backend](settings),
        CLASSIFIERS[settings.classifier_backend](settings),
        EXTRACTORS[settings.extractor_backend](settings),
        BasicValidator(),
    )
