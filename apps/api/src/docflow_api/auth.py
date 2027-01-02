"""Oturum uçları: `/v1/auth`."""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from docflow_core.passwords import hash_password, verify_password
from docflow_core.secret_box import SecretBox
from docflow_core.settings import ApiSettings
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from docflow_api.access import (
    EVERYONE,
    SESSION_COOKIE,
    Access,
    Connection,
    Principal,
    Role,
    csrf_token,
    digest,
)
from docflow_api.client_address import client_address
from docflow_api.errors import ApiError, invalid, unauthenticated
from docflow_api.rate_limit import LoginLimiter
from docflow_api.second_factor import Code, read_factor, use_code

logger = logging.getLogger(__name__)

SESSION_LIFETIME = timedelta(hours=12)
MIN_PASSWORD = 12


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    tenant_id: UUID | None = None
    code: Code | None = None


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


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


def check_new_password(password: str, email: str) -> None:
    if len(password) < MIN_PASSWORD or password.strip().lower() == email:
        raise invalid(
            f"Parola en az {MIN_PASSWORD} karakter olmalı ve e-postayla aynı olmamalıdır.",
            {"min_length": MIN_PASSWORD},
        )


def lock_account(connection: Connection, user_id: UUID) -> None:
    connection.execute("SELECT FROM user_account WHERE id = %s FOR NO KEY UPDATE", [user_id])


def same_password(connection: Connection, email: str, password_hash: str | None) -> bool:
    """Parola, denetlendikten sonra değişmiş mi? Hesap satırı kilitliyken sorulur."""
    row = connection.execute("SELECT password_hash FROM auth_user(%s)", [email]).fetchone()
    return row is not None and row[0] == password_hash


def set_password(connection: Connection, user_id: UUID, password_hash: str) -> datetime:
    """Her çalışma alanındaki oturumları ve bekleyen sıfırlama bağlantılarını da geçersiz kılar."""
    row = connection.execute(
        "UPDATE user_account SET password_hash = %s, sessions_valid_after = clock_timestamp()"
        " WHERE id = %s RETURNING clock_timestamp()",
        [password_hash, user_id],
    ).fetchone()
    if row is None:
        raise unauthenticated()
    changed_at: datetime = row[0]
    return changed_at


def set_cookie(settings: ApiSettings, response: Response, value: str, lifetime: timedelta) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


def open_session(
    settings: ApiSettings,
    connection: Connection,
    principal: Principal,
    response: Response,
    email: str,
    tenant_name: str,
    created_at: datetime | None = None,
) -> Session:
    user_id = principal.actor_id
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + SESSION_LIFETIME
    connection.execute("DELETE FROM session WHERE user_id = %s AND expires_at < now()", [user_id])
    created = connection.execute(
        "INSERT INTO session (tenant_id, user_id, token_hash, created_at, expires_at)"
        " VALUES (%(tenant)s, %(user)s, %(hash)s, coalesce(%(created)s, now()), %(expires)s)"
        " RETURNING id, (SELECT role FROM membership WHERE user_id = %(user)s)",
        {
            "tenant": principal.tenant_id,
            "user": user_id,
            "hash": digest(token),
            "created": created_at,
            "expires": expires_at,
        },
    ).fetchone()
    assert created is not None  # noqa: S101
    session_id, role = created
    principal.audit(connection, "session.created", "session", session_id)
    set_cookie(settings, response, token, SESSION_LIFETIME)
    return Session(
        user=SessionUser(id=user_id, email=email),
        tenant=SessionTenant(id=principal.tenant_id, name=tenant_name),
        role=role,
        csrf_token=csrf_token(token),
        expires_at=expires_at,
    )


def confirm_password(
    settings: ApiSettings, principal: Principal, request: Request, password: str
) -> str | None:
    """Açık oturumda parolayı yeniden sorar; denetlenen özeti döner."""
    assert principal.session is not None  # noqa: S101
    email = principal.session.email
    address = client_address(request, settings.web_key)
    limiter: LoginLimiter = request.app.state.login_limiter
    limiter.attempt(address, email)
    with principal.pool.connection() as connection:
        row = connection.execute("SELECT password_hash FROM auth_user(%s)", [email]).fetchone()
    current: str | None = None if row is None else row[0]
    if not verify_password(current, password):
        # 401 değil: oturum geçerlidir, arayüz giriş sayfasına göndermemelidir.
        raise ApiError(403, "FORBIDDEN", "Mevcut parola hatalı.")
    limiter.succeeded(address, email)
    return current


def make_router(settings: ApiSettings) -> APIRouter:
    router = APIRouter(prefix="/v1/auth")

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
        box: SecretBox = request.app.state.totp_secrets
        with pool.connection() as connection:
            factor = read_factor(connection, user_id)
            if factor.enabled:
                # Çalışma alanlarının adı, ancak ikinci adım da geçilince söylenir.
                if body.code is not None:
                    limiter.code_attempt(email)
                factor.require(box, body.code)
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
        if factor.enabled:
            limiter.code_succeeded(email)

        principal = Principal(pool, tenant_id, "user", user_id)
        with principal.transaction() as connection:
            # Denetim sürerken parola değiştiyse eski parolayla oturum açılmaz.
            lock_account(connection, user_id)
            if not same_password(connection, email, password_hash):
                raise unauthenticated()
            use_code(connection, principal, box, body.code)
            return open_session(
                settings, connection, principal, response, email, tenants[tenant_id]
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
        set_cookie(settings, response, "", timedelta(0))

    @router.post("/logout-all", status_code=204)
    def logout_all(
        response: Response, principal: Annotated[Principal, Depends(Access(None, EVERYONE))]
    ) -> None:
        """Kişinin her çalışma alanındaki oturumları; bu oturum da kapanır."""
        with principal.transaction() as connection:
            connection.execute(
                "UPDATE user_account SET sessions_valid_after = clock_timestamp() WHERE id = %s",
                [principal.actor_id],
            )
            principal.audit(connection, "session.revoked_all", "user", principal.actor_id)
        set_cookie(settings, response, "", timedelta(0))

    @router.post("/password")
    def change_password(
        body: PasswordChange,
        request: Request,
        response: Response,
        principal: Annotated[Principal, Depends(Access(None, EVERYONE))],
    ) -> Session:
        """Öbür oturumlar düşer; bu tarayıcı yeni bir oturumla devam eder."""
        session, user_id = principal.session, principal.actor_id
        assert session is not None  # noqa: S101
        current_hash = confirm_password(settings, principal, request, body.current_password)
        check_new_password(body.new_password, session.email)
        if body.new_password == body.current_password:
            raise invalid("Yeni parola eskisinden farklı olmalıdır.")
        new_hash = hash_password(body.new_password)
        with principal.transaction() as connection:
            lock_account(connection, user_id)
            if not same_password(connection, session.email, current_hash):
                raise unauthenticated()
            changed_at = set_password(connection, user_id, new_hash)
            principal.audit(connection, "password.changed", "user", user_id)
            return open_session(
                settings,
                connection,
                principal,
                response,
                session.email,
                session.tenant_name,
                changed_at,
            )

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
