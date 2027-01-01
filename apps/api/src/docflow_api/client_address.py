"""Giriş sınırının saydığı istemci adresi.

Web arayüzü istekleri API'ye kendi adresinden iletir. Gerçek istemcinin adresini ayrı bir başlıkta
yazar ve web ile API'nin paylaştığı anahtarla kanıtlar; anahtarsız yazılan adres sayılmaz.
"""

from __future__ import annotations

import ipaddress
import secrets

from pydantic import SecretStr
from starlette.requests import HTTPConnection

ADDRESS_HEADER = "x-docflow-client-address"
KEY_HEADER = "x-docflow-web-key"


def client_address(request: HTTPConnection, web_key: SecretStr) -> str:
    peer = request.client.host if request.client else ""
    key = request.headers.get(KEY_HEADER, "").encode()
    if not secrets.compare_digest(key, web_key.get_secret_value().encode()):
        return peer
    try:
        address = ipaddress.ip_address(request.headers.get(ADDRESS_HEADER, ""))
    except ValueError:
        return peer
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        # Tek abone bir /64 dolusu adres kullanabilir.
        return str(ipaddress.ip_network((int(address), 64), strict=False))
    return str(address)
