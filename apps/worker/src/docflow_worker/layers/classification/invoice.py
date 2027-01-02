"""Faturayı öteki belgelerden ayıran sözcükler. Sınıflandırmada faturaya özel tek dosyadır."""

from __future__ import annotations

import re

from docflow_contracts.types import DocumentText

from docflow_worker.layers.classification.page import plain

NAMES = frozenset({"fatura", "faturasi", "efatura", "invoice"})
# "Proforma fatura" teklif yerine geçer; fatura değildir.
NOT_INVOICE = frozenset({"proforma", "pro"})
PROFORMA = "proforma invoice"  # modelin verdiği ad

NUMBER = r"(?:no|nosu|nr|num|number|numarasi|sira no|seri|kodu|(?:duzenleme )?tarihi|date|ref)\b"
# "Proforma değildir" ve "Proforma No: 7" belgenin proforma olduğunu söylemez.
IS_PROFORMA = re.compile(
    r"(?<!not )(?<!not a )pro[ -]?forma\b"
    rf"(?! ?(?:(?:fatura\w*|invoice) ?)?(?:degil|yerine gecmez|{NUMBER}|#))"
)
# GİB'in fatura senaryoları; e-Fatura karekodunun içinde durur.
SCENARIO = re.compile(r"\b(?:temel|ticari|earsiv)fatura\b")


def says_proforma(document: str) -> bool:
    return IS_PROFORMA.search(plain(document)) is not None


def coded(text: DocumentText) -> bool:
    """Karekod e-Fatura karekodu mu? İrsaliyeninki başka senaryo taşır."""
    return any(SCENARIO.search(plain(code.text)) for page in text.pages for code in page.codes)
