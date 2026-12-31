"""İstek gövdesi sınırı. Sayım akış sırasında yapılır; `Content-Length` beyanına güvenilmez."""

from __future__ import annotations

import asyncio

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_LIMIT = 64 * 1024
DRAIN_SECONDS = 10


class BodyLimitMiddleware:
    """`limits`: varsayılandan büyük gövde kabul eden yollar."""

    def __init__(self, app: ASGIApp, limits: dict[str, int]) -> None:
        self.app = app
        self.limits = limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limits.get(scope["path"], DEFAULT_LIMIT)
        headers = Headers(scope=scope)
        declared = headers.get("content-length", "")
        pending = declared not in {"", "0"} or "transfer-encoding" in headers
        received = 0

        async def read() -> Message:
            nonlocal pending, received
            message = await receive()
            received += len(message.get("body", b""))
            pending = pending and message.get("more_body", False)
            return message

        async def limited_receive() -> Message:
            if declared.isdecimal() and int(declared) > limit:
                raise HTTPException(413)
            message = await read()
            if received > limit:
                raise HTTPException(413)
            return message

        async def drain() -> None:
            """Okunmamış gövdeyle kapanan bağlantı sıfırlanır; istemci hata yanıtını göremez."""
            try:
                async with asyncio.timeout(DRAIN_SECONDS):
                    while pending and received <= 2 * limit:
                        await read()
            except TimeoutError:
                return

        async def send_after_body(message: Message) -> None:
            if message["type"] == "http.response.start":
                await drain()
            await send(message)

        await self.app(scope, limited_receive, send_after_body)
