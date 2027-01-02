"""Giriş denemesi ve istek sınırı. Sayaçlar Valkey'dedir; e-posta ve IP yalnızca özet yazılır.

Valkey kapalıysa giriş 503 döner: sınırsız parola denemesine izin verilmez. Açık oturumlar ve
API anahtarları etkilenmez: kimliği doğrulanmış isteklerin sayımı o sırada atlanır.
"""

from __future__ import annotations

import hashlib
import time
from uuid import UUID

import redis
from docflow_core.settings import Settings

from docflow_api.errors import ApiError, unavailable

WINDOW_SECONDS = 15 * 60
PER_ADDRESS_AND_EMAIL = 10
PER_ADDRESS = 100
# Dağıtık denemeyi yavaşlatır; bedeli, hesabı bilen birinin girişi geçici olarak kilitleyebilmesi.
PER_EMAIL = 50
# Çalışma alanı başına dakikada; biri bütün bağlantıları tüketip öbürlerini bekletmesin.
REQUESTS_PER_MINUTE = 1200
# Altı haneli kod yalnızca parolayı bilen tarafından denenebilir; sınır bu yüzden dardır.
CODES_PER_EMAIL = 10
SKIP_SECONDS = 10


def _key(kind: str, *parts: str) -> str:
    return f"docflow:login:{kind}:{hashlib.sha256('|'.join(parts).encode()).hexdigest()}"


class LoginLimiter:
    def __init__(self, settings: Settings) -> None:
        self.client = redis.Redis.from_url(
            settings.queue_url.get_secret_value(), socket_connect_timeout=2, socket_timeout=2
        )

    def attempt(self, address: str, email: str) -> None:
        """Parola denetiminden önce sayar; eşzamanlı istekler sınırı aşamaz."""
        self._count(
            {
                _key("pair", address, email): PER_ADDRESS_AND_EMAIL,
                _key("address", address): PER_ADDRESS,
                _key("email", email): PER_EMAIL,
            }
        )

    def code_attempt(self, email: str) -> None:
        """Kod denetiminden önce, adresten bağımsız sayar."""
        self._count({_key("code", email): CODES_PER_EMAIL})

    def _count(self, limits: dict[str, int]) -> None:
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
        self._forget(_key("pair", address, email))

    def code_succeeded(self, email: str) -> None:
        self._forget(_key("code", email))

    def _forget(self, key: str) -> None:
        try:
            self.client.delete(key)
        except redis.RedisError:
            return  # sayaç süresi dolunca kendiliğinden silinir


class RequestLimiter:
    def __init__(self, settings: Settings, limit: int = REQUESTS_PER_MINUTE) -> None:
        # Her istekte sorulur; yavaş sayaç yanıtları bekletmesin.
        self.client = redis.Redis.from_url(
            settings.queue_url.get_secret_value(), socket_connect_timeout=0.5, socket_timeout=0.5
        )
        self.limit = limit
        self.skip_until = 0.0

    def count(self, tenant_id: UUID) -> None:
        if time.monotonic() < self.skip_until:
            return
        minute, second = divmod(int(time.time()), 60)
        key = f"docflow:requests:{tenant_id}:{minute}"
        pipeline = self.client.pipeline(transaction=False)
        pipeline.incr(key)
        pipeline.expire(key, 120)
        try:
            count = pipeline.execute()[0]
        except redis.RedisError:
            self.skip_until = time.monotonic() + SKIP_SECONDS
            return
        if count > self.limit:
            raise ApiError(
                429,
                "RATE_LIMITED",
                "Çalışma alanının dakikalık istek sınırı aşıldı.",
                headers={"Retry-After": str(60 - second)},
            )
