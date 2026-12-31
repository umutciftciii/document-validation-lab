"""Giriş denemesi sınırı. Sayaçlar Valkey'dedir; e-posta ve IP yalnızca özet olarak yazılır.

Valkey kapalıysa giriş 503 döner: sınırsız parola denemesine izin verilmez. Açık oturumlar ve
API anahtarları etkilenmez.
"""

from __future__ import annotations

import hashlib

import redis
from docflow_core.settings import Settings

from docflow_api.errors import ApiError, unavailable

WINDOW_SECONDS = 15 * 60
PER_ADDRESS_AND_EMAIL = 10
PER_ADDRESS = 100
# Dağıtık denemeyi yavaşlatır; bedeli, hesabı bilen birinin girişi geçici olarak kilitleyebilmesi.
PER_EMAIL = 50


def _key(kind: str, *parts: str) -> str:
    return f"docflow:login:{kind}:{hashlib.sha256('|'.join(parts).encode()).hexdigest()}"


class LoginLimiter:
    def __init__(self, settings: Settings) -> None:
        self.client = redis.Redis.from_url(
            settings.queue_url.get_secret_value(), socket_connect_timeout=2, socket_timeout=2
        )

    def attempt(self, address: str, email: str) -> None:
        """Parola denetiminden önce sayar; eşzamanlı istekler sınırı aşamaz."""
        limits = {
            _key("pair", address, email): PER_ADDRESS_AND_EMAIL,
            _key("address", address): PER_ADDRESS,
            _key("email", email): PER_EMAIL,
        }
        pipeline = self.client.pipeline(transaction=True)
        for key in limits:
            pipeline.incr(key)
            pipeline.expire(key, WINDOW_SECONDS, nx=True)
            pipeline.ttl(key)
        try:
            results = pipeline.execute()
        except redis.RedisError as error:
            raise unavailable() from error
        waits = [
            ttl
            for count, ttl, limit in zip(results[::3], results[2::3], limits.values(), strict=True)
            if count > limit
        ]
        if waits:
            raise ApiError(
                429,
                "RATE_LIMITED",
                "Çok fazla giriş denemesi. Daha sonra yeniden deneyin.",
                headers={"Retry-After": str(max(1, *waits))},
            )

    def succeeded(self, address: str, email: str) -> None:
        try:
            self.client.delete(_key("pair", address, email))
        except redis.RedisError:
            return  # sayaç süresi dolunca kendiliğinden silinir
