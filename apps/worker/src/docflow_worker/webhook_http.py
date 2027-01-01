"""Müşterinin verdiği adrese tek istek.

Adres güvenilmez: sunucu adı burada çözülür, çözülen bütün adresler internette olmalıdır ve
bağlantı denetlenen adrese kurulur. Ad ikinci kez çözülmediği için arada değişmesi işe yaramaz.
Yönlendirme izlenmez, ortamdaki vekil ayarı kullanılmaz, yanıtın gövdesi okunmaz.
"""

from __future__ import annotations

import contextlib
import http.client
import socket
import ssl
import threading
from dataclasses import dataclass
from typing import Literal

from docflow_core.webhooks import is_public, split_target

CONNECT_SECONDS = 5
# Bağlantıdan yanıt başlığına kadar. Yanıtı damla damla gönderen sunucu da bununla kesilir.
DEADLINE_SECONDS = 15
MAX_ADDRESSES = 3

type Error = Literal["timeout", "connection_failed", "address_not_allowed"]


@dataclass(frozen=True)
class Result:
    """`status` alındıysa `error` boştur."""

    status: int | None = None
    error: Error | None = None


class _Connection(http.client.HTTPSConnection):
    """Denetlenmiş adrese bağlanır; sertifika yine sunucu adıyla doğrulanır."""

    def __init__(self, host: str, port: int, addresses: list[str], context: ssl.SSLContext) -> None:
        super().__init__(host, port, timeout=DEADLINE_SECONDS, context=context)
        self.addresses = addresses
        self.context = context

    def connect(self) -> None:
        raw = self._reach()
        raw.settimeout(DEADLINE_SECONDS)
        secure = self.context.wrap_socket(
            raw, server_hostname=self.host, do_handshake_on_connect=False
        )
        self.sock = secure  # süre dolarsa el sıkışma da kesilebilsin
        secure.do_handshake()

    def _reach(self) -> socket.socket:
        failure = OSError("adres yok")
        for address in self.addresses:
            try:
                return socket.create_connection((address, self.port), CONNECT_SECONDS)
            except OSError as error:
                failure = error
        raise failure

    def cut(self) -> None:
        if self.sock is not None:
            # SSLSocket.shutdown okuyan iş parçacığının nesnesini siler; alttaki soket kapatılır.
            with contextlib.suppress(OSError):
                socket.socket.shutdown(self.sock, socket.SHUT_RDWR)


def resolve(host: str, port: int) -> list[str]:
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


def post(
    url: str,
    body: bytes,
    headers: dict[str, str],
    *,
    private_hosts: frozenset[str] = frozenset(),
    context: ssl.SSLContext | None = None,
    deadline: float = DEADLINE_SECONDS,
) -> Result:
    """`private_hosts`: iç ağda olmasına işletmecinin izin verdiği sunucu adları."""
    try:
        host, port, path = split_target(url)
    except ValueError:
        return Result(error="address_not_allowed")
    try:
        addresses = resolve(host, port)
    except (OSError, UnicodeError):
        return Result(error="connection_failed")
    if host not in private_hosts and not all(is_public(address) for address in addresses):
        return Result(error="address_not_allowed")
    connection = _Connection(
        host, port, addresses[:MAX_ADDRESSES], context or ssl.create_default_context()
    )
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        connection.cut()

    timer = threading.Timer(deadline, expire)
    timer.start()
    try:
        connection.request("POST", path, body, headers)
        return Result(status=connection.getresponse().status)
    except (OSError, http.client.HTTPException) as error:
        late = expired.is_set() or isinstance(error, TimeoutError)
        return Result(error="timeout" if late else "connection_failed")
    finally:
        timer.cancel()
        connection.close()
