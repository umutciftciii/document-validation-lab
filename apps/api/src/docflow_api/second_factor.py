"""İki adımlı girişin kodu: zamana bağlı altı hane (RFC 6238) veya tek kullanımlık kurtarma kodu."""

from __future__ import annotations

import base64
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from docflow_core.secret_box import SecretBox
from pydantic import Field

from docflow_api.access import Connection, Principal, digest
from docflow_api.errors import ApiError

type Code = Annotated[str, Field(min_length=1, max_length=64)]

STEP_SECONDS = 30
RECOVERY_CODES = 10


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def setup_uri(secret: str, email: str) -> str:
    return (
        f"otpauth://totp/DocFlow%20AI:{quote(email, safe='')}?secret={secret}&issuer=DocFlow%20AI"
    )


def new_recovery_codes() -> list[str]:
    """Her biri 80 bit."""
    codes = (
        base64.b32encode(secrets.token_bytes(10)).decode().lower() for _ in range(RECOVERY_CODES)
    )
    return ["-".join(code[i : i + 4] for i in range(0, 16, 4)) for code in codes]


def recovery_hash(code: str) -> bytes:
    """Boşluk, tire ve harf büyüklüğü yazımdan yazıma değişebilir."""
    return digest("".join(filter(str.isalnum, code)).lower())


def code_at(secret: str, step: int) -> str:
    mac = hmac.digest(base64.b32decode(secret), step.to_bytes(8), "sha1")
    offset = mac[-1] & 15
    number = int.from_bytes(mac[offset : offset + 4]) & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def matching_step(secret: str, code: str, last_step: int) -> int | None:
    """Telefonun saati bir adım kayabilir. Kullanılmış veya ondan eski adım kabul edilmez."""
    current = int(time.time()) // STEP_SECONDS
    return next(
        (
            step
            for step in (current - 1, current, current + 1)
            if step > last_step and hmac.compare_digest(code_at(secret, step), code)
        ),
        None,
    )


@dataclass(frozen=True)
class Factor:
    secret_ciphertext: bytes | None
    enabled_at: datetime | None
    last_step: int
    recovery_hashes: list[bytes]

    @property
    def enabled(self) -> bool:
        return self.enabled_at is not None

    def after(self, box: SecretBox, code: str) -> Factor | None:
        """Kod tutuyorsa onun kullanılmış sayıldığı durum."""
        digits = "".join(code.split())
        if self.secret_ciphertext is None:
            return None
        if re.fullmatch("[0-9]{6}", digits):
            step = matching_step(box.open(self.secret_ciphertext), digits, self.last_step)
            if step is None:
                return None
            return Factor(self.secret_ciphertext, self.enabled_at, step, self.recovery_hashes)
        used = recovery_hash(code)
        if used not in self.recovery_hashes:
            return None
        left = [value for value in self.recovery_hashes if value != used]
        return Factor(self.secret_ciphertext, self.enabled_at, self.last_step, left)

    def require(self, box: SecretBox, code: str | None, status: int = 401) -> Factor:
        if code is None:
            raise ApiError(status, "TOTP_REQUIRED", "Doğrulama kodu gerekiyor.")
        after = self.after(box, code)
        if after is None:
            raise ApiError(status, "TOTP_INVALID", "Doğrulama kodu hatalı veya kullanılmış.")
        return after


def read_factor(connection: Connection, user_id: UUID) -> Factor:
    row = connection.execute("SELECT * FROM auth_totp(%s)", [user_id]).fetchone()
    return Factor(None, None, 0, []) if row is None else Factor(*row)


def write_factor(connection: Connection, user_id: UUID, factor: Factor) -> None:
    connection.execute(
        "UPDATE user_account SET totp_secret_ciphertext = %s, totp_enabled_at = %s,"
        " totp_last_step = %s, totp_recovery_hashes = %s WHERE id = %s",
        [
            factor.secret_ciphertext,
            factor.enabled_at,
            factor.last_step,
            factor.recovery_hashes,
            user_id,
        ],
    )


def use_code(
    connection: Connection,
    principal: Principal,
    box: SecretBox,
    code: str | None,
    status: int = 401,
) -> None:
    """Hesap satırı kilitliyken çağrılır: aynı kod eşzamanlı iki istekte geçmez."""
    factor = read_factor(connection, principal.actor_id)
    if not factor.enabled:
        return
    after = factor.require(box, code, status)
    write_factor(connection, principal.actor_id, after)
    if len(after.recovery_hashes) < len(factor.recovery_hashes):
        principal.audit(connection, "totp.recovery_used", "user", principal.actor_id)
