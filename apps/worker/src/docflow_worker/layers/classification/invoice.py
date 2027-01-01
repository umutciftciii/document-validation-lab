"""Faturayı öteki belgelerden ayıran sözcükler. Sınıflandırmada faturaya özel tek dosyadır."""

from __future__ import annotations

import re

NAMES = frozenset({"fatura", "faturasi", "efatura", "invoice"})
# "Proforma fatura" teklif yerine geçer; fatura değildir.
NOT_INVOICE = frozenset({"proforma", "pro"})
PROFORMA = "proforma invoice"  # modelin verdiği ad


def says_proforma(document: str) -> bool:
    return re.search(r"pro[ -]?forma", document, re.IGNORECASE) is not None
