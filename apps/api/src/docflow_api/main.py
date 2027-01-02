"""HTTP API girişi."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Literal

from docflow_core.health import (
    CheckResult,
    check_object_storage,
    check_postgres,
    check_queue,
    run_checks,
)
from docflow_core.logs import configure_logging
from docflow_core.secret_box import SecretBox
from docflow_core.settings import ApiSettings
from docflow_core.storage import ObjectStore
from fastapi import FastAPI, Response
from prometheus_client import start_http_server
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from docflow_api import (
    api_keys,
    auth,
    documents,
    errors,
    examples,
    flows,
    members,
    results,
    reviews,
    schemas,
    tenant,
    totp,
    webhooks,
)
from docflow_api.access_log import AccessLogMiddleware
from docflow_api.body_limit import BodyLimitMiddleware
from docflow_api.rate_limit import LoginLimiter, RequestLimiter

# Kuyruk kapalıyken belge kabul edilebilir: outbox bekler (ADR-009). Bu yüzden zorunlu değildir.
REQUIRED = frozenset({"postgres", "object_storage"})

METRICS_PORT = 9100


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    checks: dict[str, CheckResult]


def create_app(settings: ApiSettings) -> FastAPI:
    # Bağlantılar otomatik işlem açmaz: tenant bağlamı her işlemde yeniden kurulur.
    pool = ConnectionPool(
        settings.database_url.get_secret_value(),
        kwargs={"autocommit": True, "connect_timeout": 2},
        min_size=1,
        max_size=10,
        timeout=5,
        check=ConnectionPool.check_connection,
        open=False,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool.open(wait=False)  # veritabanı kapalıyken de açılır; durumu readyz bildirir
        try:
            yield
        finally:
            pool.close()

    # Sözleşme packages/contracts altında elle yazılır; üretilen şema yayımlanmaz.
    app = FastAPI(title="DocFlow AI", openapi_url=None, lifespan=lifespan)
    app.state.pool = pool
    app.state.login_limiter = LoginLimiter(settings)
    app.state.request_limiter = RequestLimiter(settings)
    app.state.webhook_secrets = SecretBox(settings.webhook_key, "DOCFLOW_WEBHOOK_KEY")
    app.state.totp_secrets = SecretBox(settings.totp_key, "DOCFLOW_TOTP_KEY")
    app.state.object_store = ObjectStore(settings)
    app.add_middleware(BodyLimitMiddleware, limits={"/v1/documents": documents.MAX_BODY_BYTES})
    app.add_middleware(AccessLogMiddleware)
    errors.install(app)
    app.include_router(auth.make_router(settings))
    app.include_router(totp.make_router(settings))
    app.include_router(api_keys.router)
    app.include_router(members.router)
    app.include_router(members.make_public_router(settings))
    app.include_router(flows.router)
    app.include_router(schemas.router)
    app.include_router(examples.router)
    app.include_router(documents.router)
    app.include_router(results.router)
    app.include_router(reviews.router)
    app.include_router(tenant.router)
    app.include_router(webhooks.router)

    @app.get("/healthz")
    def healthz() -> Health:
        """Süreç ayakta mı? Bağımlılıklara bakmaz."""
        return Health()

    @app.get("/readyz")
    def readyz(response: Response) -> Readiness:
        """İstek kabul edebilir mi?"""
        checks = run_checks(
            {
                "postgres": partial(check_postgres, settings),
                "queue": partial(check_queue, settings),
                "object_storage": partial(check_object_storage, settings),
            }
        )
        failed = {name for name, result in checks.items() if result != "ok"}
        if failed & REQUIRED:
            response.status_code = 503
            return Readiness(status="unavailable", checks=checks)
        return Readiness(status="degraded" if failed else "ok", checks=checks)

    return app


def app() -> FastAPI:
    """`uvicorn --factory` girişi."""
    settings = ApiSettings()
    configure_logging("api", settings.log_level)
    start_http_server(METRICS_PORT)  # yalnızca iç ağ; dışarıya açılmaz
    return create_app(settings)
