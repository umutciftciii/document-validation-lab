"""Parola özeti: Argon2id, OWASP'ın 19 MiB / 2 tur önerisi."""

from __future__ import annotations

from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher(time_cost=2, memory_cost=19_456, parallelism=1)
# Eşzamanlı giriş denemeleri belleği ve işlemciyi tüketmesin.
_slots = BoundedSemaphore(4)
# Hesap yokken de aynı süre harcansın; yanıt süresi e-postanın varlığını ele vermesin.
_UNKNOWN = _hasher.hash("bilinmeyen kullanıcı")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    with _slots:
        try:
            _hasher.verify(password_hash or _UNKNOWN, password)
        except (VerificationError, InvalidHashError):
            return False
    return password_hash is not None
