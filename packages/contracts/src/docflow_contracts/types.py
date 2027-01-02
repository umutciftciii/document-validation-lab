"""Katmanlar arasında taşınan veriler. Sayımlar ve biçimler openapi.yaml ile aynıdır."""

from __future__ import annotations

import hashlib
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

type ValueType = Literal["string", "decimal", "integer", "date", "currency", "boolean"]
type EvidenceSource = Literal["text_layer", "ocr", "qr_code", "structured", "manual"]
type MissingReason = Literal["not_found", "illegible", "not_applicable", "extraction_failed"]
type ReasonCode = Literal[
    "REVIEW_REQUIRED_BY_POLICY",
    "REQUIRED_FIELD_MISSING",
    "EVIDENCE_MISSING",
    "INVALID_FORMAT",
    "TOTAL_MISMATCH",
    "PAYABLE_MISMATCH",
    "LINE_ITEMS_MISMATCH",
    "TAX_ID_INVALID",
    "QR_MISMATCH",
    "OWN_TAX_ID_AS_SUPPLIER",
    "SUPPLIER_CORRECTED",
    "DATE_ORDER_UNCERTAIN",
    "UNSUPPORTED_DOCUMENT_TYPE",
    "DOCUMENT_TYPE_UNCERTAIN",
    "MOCK_EXTRACTOR",
]
type Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
type Ratio = Annotated[float, Field(ge=0, le=1)]
type BBox = tuple[Ratio, Ratio, Ratio, Ratio]
type PageNumber = Annotated[int, Field(ge=1)]


class Contract(BaseModel):
    """Bilinmeyen alan hatadır: model çıktısındaki fazlalık sessizce kabul edilmez."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --- Belge şeması ---


type Description = Annotated[str, Field(max_length=500)]


class FieldDefinition(Contract):
    name: Name
    type: ValueType
    required: bool
    critical: bool = False
    description: Description = ""


class TableDefinition(Contract):
    name: Name
    description: Description = ""
    required: bool
    columns: Annotated[list[FieldDefinition], Field(min_length=1, max_length=15)]


class DocumentSchema(Contract):
    """Belge türünden bağımsız çıkarım şeması; fatura yalnızca bir örneğidir."""

    name: Name
    version: Annotated[int, Field(ge=1, le=9999)]
    document_type: Name
    description: Description = ""
    fields: Annotated[list[FieldDefinition], Field(min_length=1, max_length=60)]
    tables: Annotated[list[TableDefinition], Field(max_length=5)]
    rules: list[str]

    @model_validator(mode="after")
    def _names_are_unique(self) -> Self:
        """Sonuçta alan, adıyla bulunur; aynı ad iki değeri birbirine karıştırırdı."""
        groups = [[*(f.name for f in self.fields), *(t.name for t in self.tables)], self.rules]
        groups += [[column.name for column in table.columns] for table in self.tables]
        if any(len(set(names)) != len(names) for names in groups):
            raise ValueError("ad tekrarı")
        return self


# --- Metin ---


class Word(Contract):
    """`confidence` kelimenin en kuşkulu harfinindir; metin katmanında yoktur."""

    text: str
    bbox: BBox
    confidence: Ratio | None = None


class Code(Contract):
    """Karekod. İçeriği metin gibi güvenilmeyen veridir."""

    text: Annotated[str, Field(min_length=1, max_length=4096)]
    bbox: BBox


class Page(Contract):
    number: PageNumber
    source: Literal["text_layer", "ocr"]
    words: list[Word]
    codes: list[Code] = []


class DocumentText(Contract):
    """OCR katmanının çıktısı. Metin güvenilmeyen veridir; içindeki talimatlar yürütülmez."""

    pages: list[Page]

    @property
    def is_empty(self) -> bool:
        return not any(page.words for page in self.pages)

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class Classification(Contract):
    """`document_type` None ise karar verilemedi; belge şemanın türünde sayılır ve kişi inceler."""

    document_type: Name | None
    confidence: Ratio | None = None


# --- Alanlar ---


class Evidence(Contract):
    source: EvidenceSource
    page: PageNumber | None
    bbox: BBox | None
    excerpt: Annotated[str, Field(max_length=500)] | None


class FieldValue(Contract):
    """Değer yoksa neden zorunludur, değer varsa yasaktır (ADR-004)."""

    value: str | int | bool | None
    raw_value: str | None = None
    missing_reason: MissingReason | None = None
    confidence: Ratio | None = None
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def _value_or_reason(self) -> Self:
        if (self.value is None) != (self.missing_reason is not None):
            raise ValueError("değer ya da eksiklik nedeni, yalnızca biri bulunur")
        if self.value is None and self.evidence is not None:
            raise ValueError("olmayan değerin kanıtı olmaz")
        return self

    @classmethod
    def missing(cls, reason: MissingReason) -> Self:
        return cls(value=None, missing_reason=reason)


class Extraction(Contract):
    """Çıkarım katmanının çıktısı. Şemada olmayan ad doğrulamada reddedilir."""

    fields: dict[str, FieldValue]
    tables: dict[str, list[dict[str, FieldValue]]]
    reasons: list[ReasonCode] = []


class Example(Contract):
    """Kişinin onayladığı belge: aynı tasarımdaki yeni belge okunurken modele gösterilir.

    `layout` belgenin düz metnidir ve belge metni kadar güvenilmez; değerler kişinin onayıdır.
    Türe sonradan eklenen alan `fields` ve `tables` içinde yoktur.
    """

    layout: str
    fields: dict[str, FieldValue]
    tables: dict[str, list[dict[str, FieldValue]]]


class ValidatedField(Contract):
    value_type: ValueType
    field: FieldValue
    codes: list[ReasonCode] = []


class ValidatedExtraction(Contract):
    """Şemadaki her alanı içerir. `unchecked_rules`: şemanın istediği, bakılmayan kurallar."""

    fields: dict[str, ValidatedField]
    tables: dict[str, list[dict[str, ValidatedField]]]
    reasons: list[ReasonCode]
    unchecked_rules: list[str] = []
