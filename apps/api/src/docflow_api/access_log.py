"""Erişim logu: yol şablonu, durum, süre. Sorgu dizesi, gövde ve başlıklar yazılmaz."""

from __future__ import annotations

import logging
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("docflow_api.access")


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = request_id
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            route = getattr(scope.get("route"), "path", None)
            quiet = route in {"/healthz", "/readyz"} and status < 500
            logger.log(
                logging.DEBUG if quiet else logging.INFO,
                "istek",
                extra={
                    "request_id": request_id,
                    "tenant_id": str(scope["state"].get("tenant_id", "")),
                    "document_id": str(scope.get("path_params", {}).get("document_id", "")),
                    "method": scope["method"],
                    "route": route or "(eşleşmedi)",
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
