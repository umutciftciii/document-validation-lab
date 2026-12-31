"""Sözleşmedeki `Error` gövdesi. İstek içeriği yanıta veya loga konmaz."""

from __future__ import annotations

import logging
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def unauthenticated() -> ApiError:
    return ApiError(401, "UNAUTHENTICATED", "Kimlik doğrulanamadı.")


def not_found() -> ApiError:
    return ApiError(404, "NOT_FOUND", "Kayıt bulunamadı.")


def invalid(message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(422, "VALIDATION_FAILED", message, details)


def unavailable() -> ApiError:
    return ApiError(503, "SERVICE_UNAVAILABLE", "Hizmet geçici olarak kullanılamıyor.")


def respond(request: Request, error: ApiError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    body: dict[str, Any] = {
        "code": error.code,
        "message": error.message,
        "request_id": request_id,
    }
    if error.details is not None:
        body["details"] = jsonable_encoder(error.details)
    return JSONResponse(
        body, error.status, headers={"X-Request-Id": request_id} | (error.headers or {})
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    def api_error(request: Request, error: ApiError) -> JSONResponse:
        return respond(request, error)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, error: HTTPException) -> JSONResponse:
        if error.status_code == 404:
            return respond(request, not_found())
        if error.status_code == 413:
            return respond(
                request,
                ApiError(413, "FILE_TOO_LARGE", "İstek gövdesi izin verilen boyutu aşıyor."),
            )
        code = "NOT_FOUND" if error.status_code == 405 else "VALIDATION_FAILED"
        headers = dict(error.headers or {})
        return respond(
            request, ApiError(error.status_code, code, "İstek kabul edilmedi.", headers=headers)
        )

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        # Biçimi bozuk kimlik, var olmayan kayıttır.
        if any(item["loc"][0] == "path" for item in error.errors()):
            return respond(request, not_found())
        # Pydantic hatası girilen değeri de taşır (parola dahil); yalnızca yer ve tür döner.
        fields = [{"loc": item["loc"], "type": item["type"]} for item in error.errors()]
        return respond(request, invalid("İstek geçersiz.", {"errors": fields}))

    @app.exception_handler(psycopg.DataError)
    def data_error(request: Request, error: psycopg.DataError) -> JSONResponse:
        """Veritabanının kabul etmediği değer; ör. metin içinde NUL."""
        return respond(request, invalid("İstek geçersiz."))

    @app.exception_handler(psycopg.OperationalError)
    def database_down(request: Request, error: psycopg.OperationalError) -> JSONResponse:
        logger.error("veritabanı yanıt vermiyor", extra={"error_type": type(error).__name__})
        return respond(request, unavailable())

    @app.exception_handler(Exception)
    def unexpected(request: Request, error: Exception) -> JSONResponse:
        return respond(request, ApiError(500, "INTERNAL_ERROR", "Beklenmeyen hata."))
