"""Ortam değişkenlerinden okunan ayarlar. Eksik ayar açılışta hata verir."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class QueueSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCFLOW_", extra="ignore")

    queue_url: SecretStr
    log_level: str = "INFO"


class DispatcherSettings(QueueSettings):
    """Göndericiye uygulama veritabanı ve nesne deposu bilgisi verilmez."""

    dispatcher_database_url: SecretStr


class MonitorSettings(DispatcherSettings):
    """İzleyiciye uygulama veritabanı ve nesne deposu bilgisi verilmez."""

    api_url: str = "http://api:8000"
    api_metrics_url: str = "http://api:9100/metrics"


class WebhookSettings(QueueSettings):
    """İnternete çıkan göndericiye nesne deposu bilgisi verilmez."""

    database_url: SecretStr
    webhook_key: SecretStr
    # Bildirimdeki `result_url` bununla kurulur.
    public_api_url: str
    # İç ağda olmasına izin verilen alıcı adları, virgülle. Boşken iç ağa hiç istek gitmez.
    webhook_private_hosts: str = ""

    @property
    def allowed_private_hosts(self) -> frozenset[str]:
        names = (name.strip().lower() for name in self.webhook_private_hosts.split(","))
        return frozenset(name for name in names if name)


class Settings(QueueSettings):
    database_url: SecretStr
    s3_endpoint_url: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str
    # Yalnızca http ile çalışan yerel ortamda kapatılır.
    cookie_secure: bool = True
    # `local`, imajdaki modelle okur. Ücretli servis ayrıca onay ister.
    ocr_backend: str = "mock"
    ocr_models: Path = Path("/models")
    ocr_dpi: int = 200
    classifier_backend: str = "mock"
    extractor_backend: str = "mock"
    model_url: str = "http://model:8080"


class CleanerSettings(Settings):
    """Silinecek belgeleri gönderici rolüyle bulur, uygulama rolüyle siler."""

    dispatcher_database_url: SecretStr


class ApiSettings(Settings):
    """Gizli değerleri şifreler. Belge açan worker'a bu anahtarlar verilmez."""

    webhook_key: SecretStr
    totp_key: SecretStr
    # Web arayüzünün ilettiği istemci adresini kanıtlar (`client_address.py`).
    web_key: Annotated[SecretStr, Field(min_length=32)]


@lru_cache
def get_settings() -> Settings:
    return Settings()
