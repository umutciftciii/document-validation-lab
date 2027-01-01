"""Oturum uçları: `/v1/auth`."""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from docflow_core.passwords import verify_password
from docflow_core.settings import ApiSettings
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from docflow_api.access import (
    EVERYONE,
    SESSION_COOKIE,
    Access,
    Principal,
    Role,
    csrf_token,
    digest,
)
from docflow_api.client_address import client_address
from docflow_api.errors import invalid, unauthenticated
from docflow_api.rate_limit import LoginLimiter

logger = logging.getLogger(__name__)

SESSION_LIFETIME = timedelta(hours=12)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    tenant_id: UUID | None = None


class SessionUser(BaseModel):
    id: UUID
    email: str


class SessionTenant(BaseModel):
    id: UUID
    name: str


class Session(BaseModel):
    user: SessionUser
    tenant: SessionTenant
    role: Role
    csrf_token: str
    expires_at: datetime


def make_router(settings: ApiSettings) -> APIRouter:
    router = APIRouter(prefix="/v1/auth")

    def set_cookie(response: Response, value: str, lifetime: timedelta) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            value,
            max_age=int(lifetime.total_seconds()),
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure,
        )

    @router.post("/login")
    def login(body: LoginRequest, request: Request, response: Response) -> Session:
        limiter: LoginLimiter = request.app.state.login_limiter
        pool = request.app.state.pool
        address = client_address(request, settings.web_key)
        email = body.email.strip().lower()
        limiter.attempt(address, email)

        with pool.connection() as connection:
            user = connection.execute(
                "SELECT user_id, password_hash FROM auth_user(%s)", [email]
            ).fetchone()
        # Parola denetimi sürerken bağlantı tutulmaz.
        user_id, password_hash = user or (None, None)
        if not verify_password(password_hash, body.password) or user_id is None:
            logger.warning("giriş reddedildi")
            raise unauthenticated()
        with pool.connection() as connection:
            tenants = dict(
                connection.execute(
                    "SELECT tenant_id, name FROM auth_tenants(%s)", [user_id]
                ).fetchall()
            )
        if body.tenant_id is None and len(tenants) > 1:
            choices = [{"id": key, "name": name} for key, name in tenants.items()]
            raise invalid("Birden çok tenant var; tenant_id gönderin.", {"tenants": choices})
        tenant_id = body.tenant_id or next(iter(tenants), None)
        if tenant_id is None or tenant_id not in tenants:
            raise unauthenticated()
        limiter.succeeded(address, email)

        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + SESSION_LIFETIME
        principal = Principal(pool, tenant_id, "user", user_id)
        with principal.transaction() as connection:
            connection.execute(
                "DELETE FROM session WHERE user_id = %s AND expires_at < now()", [user_id]
            )
            created = connection.execute(
                "INSERT INTO session (tenant_id, user_id, token_hash, expires_at)"
                " VALUES (%(tenant)s, %(user)s, %(hash)s, %(expires)s) RETURNING id,"
                " (SELECT role FROM membership WHERE user_id = %(user)s)",
                {
                    "tenant": tenant_id,
                    "user": user_id,
                    "hash": digest(token),
                    "expires": expires_at,
                },
            ).fetchone()
            assert created is not None  # noqa: S101
            session_id, role = created
            principal.audit(connection, "session.created", "session", session_id)
        set_cookie(response, token, SESSION_LIFETIME)
        return Session(
            user=SessionUser(id=user_id, email=email),
            tenant=SessionTenant(id=tenant_id, name=tenants[tenant_id]),
            role=role,
            csrf_token=csrf_token(token),
            expires_at=expires_at,
        )

    @router.post("/logout", status_code=204)
    def logout(
        response: Response, principal: Annotated[Principal, Depends(Access(None, EVERYONE))]
    ) -> None:
        assert principal.session is not None  # noqa: S101
        with principal.transaction() as connection:
            connection.execute(
                "UPDATE session SET revoked_at = now() WHERE id = %s", [principal.session.id]
            )
            principal.audit(connection, "session.revoked", "session", principal.session.id)
        set_cookie(response, "", timedelta(0))

    @router.get("/me")
    def me(principal: Annotated[Principal, Depends(Access(None, EVERYONE))]) -> Session:
        session = principal.session
        assert session is not None  # noqa: S101
        return Session(
            user=SessionUser(id=principal.actor_id, email=session.email),
            tenant=SessionTenant(id=principal.tenant_id, name=session.tenant_name),
            role=session.role,
            csrf_token=session.csrf_token,
            expires_at=session.expires_at,
        )

    return router
