"""Katman arayüzleri. Uygulamalar birbirini içe aktarmaz; sırayı worker'daki pipeline kurar.

`version`, sonucun hangi uygulamayla üretildiğini gösterir ve sonuçla birlikte saklanır.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import BinaryIO, Protocol

from docflow_contracts.types import (
    Classification,
    DocumentSchema,
    DocumentText,
    Example,
    Extraction,
    ValidatedExtraction,
)


class ExtractionInvalid(Exception):
    """Çıktı şemaya uymuyor. Eksik parça tahminle tamamlanmaz."""


class LayerUnavailable(Exception):
    """Katmanın kullandığı iç servis yanıt vermiyor; iş yeniden denenir."""


@dataclass(frozen=True)
class SourceFile:
    """Ön denetimden geçmiş dosya. İçeriği yalnızca yalıtılmış süreçte ayrıştırılır."""

    content: BinaryIO
    mime_type: str
    sha256: bytes
    page_count: int


class OcrAdapter(Protocol):
    version: str

    def read(self, file: SourceFile) -> DocumentText: ...


class ClassifierAdapter(Protocol):
    """`types`: adıyla tanıdığı türler. Ötekilerin hepsi "other"dır, hangisi olduğu bilinmez."""

    version: str
    types: frozenset[str]

    def classify(self, text: DocumentText) -> Classification: ...


class ExtractorAdapter(Protocol):
    version: str

    def extract(
        self,
        text: DocumentText,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        examples: Sequence[Example] = (),
    ) -> Extraction:
        """`own_ids`: belgeyi yükleyen kuruluşun kendi numaraları; alıcı ile satıcıyı ayırır.

        `examples`: bu şemayla onaylanmış örnekler. Hangisinin benzediğine çıkarıcı karar verir.
        """
        ...


@dataclass(frozen=True)
class StructuredReading:
    """`document_type` dosyanın kendi bildirimidir; tanınmayan tür "other"dır ve alanı okunmaz."""

    document_type: str
    extraction: Extraction


class StructuredSourceAdapter(Protocol):
    """Alanları adıyla taşıyan dosya (ör. e-Fatura XML'i): OCR, sınıflandırma ve model çalışmaz.

    `types`: adıyla tanıdığı türler; ötekilerin hepsi "other"dır.
    """

    version: str
    types: frozenset[str]

    def read(self, file: BinaryIO, schema: DocumentSchema) -> StructuredReading: ...


class Validator(Protocol):
    version: str

    def validate(
        self,
        extraction: Extraction,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        codes: Collection[str] = (),
    ) -> ValidatedExtraction:
        """`own_ids`: belgeyi yükleyen kuruluşun kendi numaraları (`tax_ids.normal`).

        `codes`: belgedeki karekodların içeriği; güvenilmeyen veridir.
        """
        ...
