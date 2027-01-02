"""İki adımlı girişi açma ve kapatma: `/v1/auth/totp` (TEC-107)."""

from datetime import UTC, datetime
from typing import Annotated

from docflow_core.secret_box import SecretBox
from docflow_core.settings import ApiSettings
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from docflow_api.access import EVERYONE, Access, Principal
from docflow_api.auth import (
    Session,
    confirm_password,
    lock_account,
    open_session,
    same_password,
)
from docflow_api.errors import ApiError, unauthenticated
from docflow_api.rate_limit import LoginLimiter
from docflow_api.second_factor import (
    Code,
    Factor,
    new_recovery_codes,
    new_secret,
    read_factor,
    recovery_hash,
    setup_uri,
    use_code,
    write_factor,
)

Member = Annotated[Principal, Depends(Access(None, EVERYONE))]
NONE = Factor(None, None, 0, [])


class TotpStatus(BaseModel):
    enabled_at: datetime | None
    recovery_codes_left: int


class TotpSetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256)


class TotpSetup(BaseModel):
    secret: str
    uri: str


class TotpConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code


class TotpEnabled(BaseModel):
    session: Session
    recovery_codes: list[str]


class TotpDisable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256)
    code: Code


def already_enabled() -> ApiError:
    return ApiError(409, "INVALID_STATE", "İki adımlı giriş zaten açık.")


def make_router(settings: ApiSettings) -> APIRouter:
    router = APIRouter(prefix="/v1/auth/totp")

    @router.get("")
    def status(principal: Member) -> TotpStatus:
        with principal.pool.connection() as connection:
            factor = read_factor(connection, principal.actor_id)
        return TotpStatus(
            enabled_at=factor.enabled_at, recovery_codes_left=len(factor.recovery_hashes)
        )

    @router.post("", status_code=201)
    def start(body: TotpSetupRequest, principal: Member, request: Request) -> TotpSetup:
        """Kod girilene kadar girişte sorulmaz; yeniden başlatılırsa önceki anahtar düşer."""
        session, user_id = principal.session, principal.actor_id
        assert session is not None  # noqa: S101
        password_hash = confirm_password(settings, principal, request, body.password)
        box: SecretBox = request.app.state.totp_secrets
        secret = new_secret()
        with principal.transaction() as connection:
            lock_account(connection, user_id)
            if not same_password(connection, session.email, password_hash):
                raise unauthenticated()
            if read_factor(connection, user_id).enabled:
                raise already_enabled()
            write_factor(connection, user_id, Factor(box.seal(secret), None, 0, []))
        return TotpSetup(secret=secret, uri=setup_uri(secret, session.email))

    @router.post("/confirm")
    def confirm(
        body: TotpConfirmation, principal: Member, request: Request, response: Response
    ) -> TotpEnabled:
        """Öbür oturumlar düşer: ikinci adımı geçmeden açılmışlardı."""
        session, user_id = principal.session, principal.actor_id
        assert session is not None  # noqa: S101
        limiter: LoginLimiter = request.app.state.login_limiter
        limiter.code_attempt(session.email)
        codes = new_recovery_codes()
        with principal.transaction() as connection:
            lock_account(connection, user_id)
            factor = read_factor(connection, user_id)
            if factor.enabled:
                raise already_enabled()
            if factor.secret_ciphertext is None:
                raise ApiError(409, "INVALID_STATE", "Önce kurulumu başlatın.")
            after = factor.require(request.app.state.totp_secrets, body.code, 403)
            enabled = Factor(
                after.secret_ciphertext,
                datetime.now(UTC),
                after.last_step,
                [recovery_hash(code) for code in codes],
            )
            write_factor(connection, user_id, enabled)
            row = connection.execute(
                "UPDATE user_account SET sessions_valid_after = clock_timestamp() WHERE id = %s"
                " RETURNING clock_timestamp()",
                [user_id],
            ).fetchone()
            if row is None:
                raise unauthenticated()
            principal.audit(connection, "totp.enabled", "user", user_id)
            fresh = open_session(
                settings,
                connection,
                principal,
                response,
                session.email,
                session.tenant_name,
                row[0],
            )
        limiter.code_succeeded(session.email)
        return TotpEnabled(session=fresh, recovery_codes=codes)

    @router.post("/disable", status_code=204)
    def disable(body: TotpDisable, principal: Member, request: Request) -> None:
        session, user_id = principal.session, principal.actor_id
        assert session is not None  # noqa: S101
        password_hash = confirm_password(settings, principal, request, body.password)
        limiter: LoginLimiter = request.app.state.login_limiter
        limiter.code_attempt(session.email)
        with principal.transaction() as connection:
            lock_account(connection, user_id)
            if not same_password(connection, session.email, password_hash):
                raise unauthenticated()
            if not read_factor(connection, user_id).enabled:
                raise ApiError(409, "INVALID_STATE", "İki adımlı giriş zaten kapalı.")
            use_code(connection, principal, request.app.state.totp_secrets, body.code, 403)
            write_factor(connection, user_id, NONE)
            principal.audit(connection, "totp.disabled", "user", user_id)
        limiter.code_succeeded(session.email)

    return router
