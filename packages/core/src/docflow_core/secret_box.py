"""Geri okunması gereken gizli değerleri veritabanında şifreli tutar."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, MultiFernet
from pydantic import SecretStr


class SecretBox:
    """Anahtar virgülle ayrılmış liste olabilir: ilki şifreler, hepsi çözer. Böylece değişir."""

    def __init__(self, keys: SecretStr, name: str) -> None:
        values = [key for key in keys.get_secret_value().split(",") if key]
        if not values or any(len(key) < 32 for key in values):
            raise ValueError(f"{name} en az 32 karakter olmalı")
        digests = (hashlib.sha256(key.encode()).digest() for key in values)
        self._box = MultiFernet([Fernet(base64.urlsafe_b64encode(digest)) for digest in digests])

    def seal(self, secret: str) -> bytes:
        return self._box.encrypt(secret.encode())

    def open(self, sealed: bytes) -> str:
        return self._box.decrypt(sealed).decode()
