"""Webhook olayının kaydı, hedef adresin biçimi ve hedefin gizli değeri.

Olay, belgenin durumunu değiştiren işlemin içinde yazılır: durum değiştiyse bildirimi kaybolmaz,
değişmediyse bildirim gitmez (ADR-009). Gönderim ayrı süreçtedir.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from cryptography.fernet import Fernet, MultiFernet
from pydantic import SecretStr

PORTS = frozenset({443, 8443})

# Hedef bu arada silinirse satırı atlanır: yabancı anahtar hatası belgenin işlemini düşürmesin.
EMIT = """
WITH target AS MATERIALIZED (
  SELECT id FROM webhook_endpoint WHERE enabled AND %(type)s = ANY (subscribed_events)
  FOR KEY SHARE
), event AS (
  INSERT INTO webhook_event (tenant_id, document_id, job_id, type)
  SELECT %(tenant)s, %(document)s, %(job)s, %(type)s WHERE EXISTS (SELECT FROM target)
  RETURNING id
)
INSERT INTO webhook_delivery (tenant_id, endpoint_id, event_id, attempt, next_retry_at)
SELECT %(tenant)s, target.id, event.id, 1, now() FROM target, event
"""


def emit(
    connection: psycopg.Connection[Any],
    tenant_id: UUID,
    document_id: UUID,
    job_id: UUID,
    status: str,
) -> None:
    """Yeni durumu, o olayı isteyen hedeflerin sırasına yazar. Hedef yoksa iz bırakmaz."""
    values = {
        "tenant": tenant_id,
        "document": document_id,
        "job": job_id,
        "type": f"document.{status}",
    }
    connection.execute(EMIT, values)


def is_public(address: str) -> bool:
    """İnternetteki bir makinenin adresi mi? İçinde IPv4 taşıyan IPv6 adresleri kabul edilmez."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and (
        ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")
    ):
        return False
    return ip.is_global and not ip.is_multicast


def split_target(url: str) -> tuple[str, int, str]:
    """Sunucu, port ve yol. Kabul edilmeyen adreste ValueError."""
    if any(not "!" <= character <= "~" for character in url):
        raise ValueError("adres")
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    if parts.scheme != "https" or not host or port not in PORTS:
        raise ValueError("adres")
    if "@" in parts.netloc or "#" in url:
        raise ValueError("adres")
    try:
        public = is_public(host)
    except ValueError:  # ad; çözüldüğü adrese gönderirken bakılır
        public = True
    if not public:
        raise ValueError("adres")
    return host, port, (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


class SecretBox:
    """Hedefin gizli değerini veritabanında şifreli tutar.

    Anahtar virgülle ayrılmış liste olabilir: ilki şifreler, hepsi çözer. Böylece değiştirilebilir.
    """

    def __init__(self, keys: SecretStr) -> None:
        names = [key for key in keys.get_secret_value().split(",") if key]
        if not names or any(len(key) < 32 for key in names):
            raise ValueError("DOCFLOW_WEBHOOK_KEY en az 32 karakter olmalı")
        digests = (hashlib.sha256(key.encode()).digest() for key in names)
        self._box = MultiFernet([Fernet(base64.urlsafe_b64encode(digest)) for digest in digests])

    def seal(self, secret: str) -> bytes:
        return self._box.encrypt(secret.encode())

    def open(self, sealed: bytes) -> str:
        return self._box.decrypt(sealed).decode()
