"""Yerel sınıflandırıcı: basılı başlık ile modelin yanıtı çelişmiyorsa türü söyler.

Fatura olmayan belgeden alan çıkarılmaz; bu yüzden yanlış "other" da yanlış "invoice" kadar
pahalıdır. İkisi çelişirse karar verilmez ve belge kişiye kalır.
"""

from __future__ import annotations

from docflow_contracts.types import Classification, DocumentText

from docflow_worker.layers.classification.invoice import PROFORMA, says_proforma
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
    version = "title-nuextract3-q4-1"
    types = frozenset({"invoice"})

    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._model = ModelService(url, seconds)

    def classify(self, text: DocumentText) -> Classification:
        if text.is_empty:
            return Classification(document_type=None)
        document = page_text(text)
        said = judged(self.ask(document), document)
        return Classification(document_type=agreed(title_type(text), said))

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


def judged(answer: str | None, document: str) -> str | None:
    """Model listede olmayan bir ad da verebilir ("packing slip"); o da fatura değildir."""
    if not answer:
        return None
    # Proforma, belgede öyle yazdığı için proformadır; yazmıyorsa model yalnızca faturayı görmüştür.
    if answer == "invoice" or (answer == PROFORMA and not says_proforma(document)):
        return "invoice"
    if "invoice" in answer and answer != PROFORMA:
        return None
    return "other"


def agreed(title: str | None, model: str | None) -> str | None:
    """Başlık bulunamazsa model yeter; model yanıt veremezse karar yoktur."""
    return model if title in (None, model) else None
