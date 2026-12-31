"""Belgenin kendisinden kaynaklanan, yeniden denemenin düzeltmeyeceği hatalar."""

from __future__ import annotations


class DocumentError(Exception):
    """`code` sözleşmedeki `ErrorCode` değerlerinden biridir."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
