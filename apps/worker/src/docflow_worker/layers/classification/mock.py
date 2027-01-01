"""Başlık sözcüğüne bakar. Metin yoksa karar vermez."""

from __future__ import annotations

from docflow_contracts.types import Classification, DocumentText

INVOICE_WORDS = ("fatura", "invoice")


class MockClassifier:
    version = "mock-1"
    types = frozenset({"invoice"})

    def classify(self, text: DocumentText) -> Classification:
        if text.is_empty:
            return Classification(document_type=None)
        # Türkçe büyük "I" ve "İ" için: casefold "İ"yi iki karaktere böler.
        words = " ".join(w.text for page in text.pages for w in page.words)
        words = words.replace("İ", "i").casefold()
        known = any(word in words for word in INVOICE_WORDS)
        return Classification(document_type="invoice" if known else "other")
