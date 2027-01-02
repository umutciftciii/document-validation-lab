"""Yerel sınıflandırıcı: basılı başlık ile modelin yanıtı çelişmiyorsa türü söyler.

"other" sayılan belgeden alan çıkarılmaz. Faturayı yanlışlıkla reddetmek en pahalı hata olduğu için
bunu yalnızca ikisi birlikte söyleyebilir. Karar verilemeyen belge işlenir, türünü kişi denetler.
"""

from __future__ import annotations

from docflow_contracts.types import Classification, DocumentText

from docflow_worker.layers.classification.invoice import PROFORMA, coded, says_proforma
from docflow_worker.layers.classification.page import lines
from docflow_worker.layers.classification.title import title_type
from docflow_worker.model_service import AnswerInvalid, ModelService

# Modele yakın türler de sunulur; yalnızca "invoice" ve "other" sorulunca hepsi faturaya benzer.
TYPES = (
    *("invoice", PROFORMA, "credit note", "delivery note", "purchase order"),
    *("quotation", "receipt", "bank transfer receipt", "account statement", "contract"),
    *("letter", "form", "other"),
)
LONGEST = 60  # satır
ANSWER_TOKENS = 40
SECONDS = 120  # yanıt yaklaşık 5 sn sürer; gerisi model başka belgeyle meşgulken bekleme payıdır


class LocalClassifier:
    version = "title-nuextract3-q4-2"
    types = frozenset({"invoice"})

    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._model = ModelService(url, seconds)

    def classify(self, text: DocumentText) -> Classification:
        if text.is_empty:
            return Classification(document_type=None)
        return Classification(document_type=decided(text, self.ask(page_text(text))))

    def ask(self, document: str) -> str | None:
        try:
            answer = self._model.ask(document, {"document_type": list(TYPES)}, ANSWER_TOKENS)
        except AnswerInvalid:
            return None
        found = answer.get("document_type")
        return found if isinstance(found, str) else None


def page_text(text: DocumentText) -> str:
    rows = lines(text)[:LONGEST]
    return "\n".join("    ".join(piece.text for piece in row) for row in rows)


def decided(text: DocumentText, answer: str | None) -> str | None:
    printed = "invoice" if coded(text) else title_type(text)
    if answer == PROFORMA and not says_proforma(page_text(text)):
        # Modelin yanıtının dayanağı belgede yok; fatura başlığını da yanlışlamaz.
        return "invoice" if printed == "invoice" else None
    return agreed(printed, judged(answer))


def judged(answer: str | None) -> str | None:
    """Model listede olmayan bir ad da verebilir ("packing slip"); o da fatura değildir."""
    if not answer:
        return None
    if answer == "invoice":
        return "invoice"
    return None if "invoice" in answer and answer != PROFORMA else "other"


def agreed(title: str | None, model: str | None) -> str | None:
    """Başlık bulunamazsa model "fatura" diyebilir ama belgeyi tek başına reddedemez."""
    if title is None:
        return "invoice" if model == "invoice" else None
    return title if title == model else None
