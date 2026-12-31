"""HTTP API girişi. İş uçları S0-5 ve sonrasında eklenir."""

from __future__ import annotations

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
from docflow_core.settings import Settings, get_settings
from fastapi import FastAPI, Response
from pydantic import BaseModel

from docflow_api.access_log import AccessLogMiddleware

# Kuyruk kapalıyken belge kabul edilebilir: outbox bekler (ADR-009). Bu yüzden zorunlu değildir.
REQUIRED = frozenset({"postgres", "object_storage"})


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    checks: dict[str, CheckResult]


def create_app(settings: Settings) -> FastAPI:
    # Sözleşme packages/contracts altında elle yazılır; üretilen şema yayımlanmaz.
    app = FastAPI(title="DocFlow AI", openapi_url=None)
    app.add_middleware(AccessLogMiddleware)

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
    settings = get_settings()
    configure_logging("api", settings.log_level)
    return create_app(settings)
