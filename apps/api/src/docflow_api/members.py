"""Üyeler ve davetler: `/v1/members`, `/v1/invitations`, `/v1/auth/invitation`.

Davet e-postayla gönderilmez: tek kullanımlık belirteç yalnızca oluşturma yanıtında görünür ve onu
davet eden kişi iletir. E-postanın gerçekten o kişiye ait olduğu bu yüzden doğrulanmış sayılmaz.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import psycopg
from docflow_core.passwords import hash_password, verify_password
from docflow_core.settings import ApiSettings
from fastapi import APIRouter, Depends, Request
from psycopg.rows import class_row
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from docflow_api.access import MANAGERS, Access, Connection, Principal, Role, digest
from docflow_api.auth import check_new_password, lock_account, set_password
from docflow_api.client_address import client_address
from docflow_api.errors import ApiError, not_found, unauthenticated
from docflow_api.pagination import Item, Page, PageRequest, page_sql
from docflow_api.rate_limit import LoginLimiter
from docflow_api.second_factor import Factor, read_factor, write_factor

INVITATION_LIFETIME = timedelta(days=3)
MAX_MEMBERS = 200
MAX_INVITATIONS = 50
RESET_LIFETIME = timedelta(days=1)

router = APIRouter(prefix="/v1")
Manager = Annotated[Principal, Depends(Access(None, MANAGERS))]
type Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
MEMBERS = (
    "SELECT id, email, role, created_at, api_keys, totp_enabled"
    " FROM (SELECT m.user_id AS id, u.email, m.role, u.totp_enabled_at IS NOT NULL AS totp_enabled,"
    " m.created_at, ARRAY(SELECT k.name FROM api_key k WHERE k.created_by = m.user_id"
    " AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > now())"
    " ORDER BY k.created_at DESC, k.id) AS api_keys"
    " FROM membership m JOIN user_account u ON u.id = m.user_id) AS member"
)
INVITATION_COLUMNS = "id, email, role, created_at, expires_at"


class Member(Item):
    email: str
    role: Role
    api_keys: list[str]
    totp_enabled: bool


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class Invitation(Item):
    email: str
    role: Role
    expires_at: datetime


class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    role: Role


class InvitationCreated(BaseModel):
    invitation: Invitation
    token: str


class OneTimeToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)


class TokenAndPassword(OneTimeToken):
    password: str = Field(min_length=1, max_length=256)


class InvitationInfo(BaseModel):
    email: str
    role: Role
    tenant_name: str


class PasswordResetCreated(BaseModel):
    token: str
    expires_at: datetime


class PasswordResetInfo(BaseModel):
    email: str
    tenant_name: str


def manage(principal: Principal, *roles: str) -> None:
    """Sahipliği yalnızca sahip verir, değiştirir veya kaldırır."""
    assert principal.session is not None  # noqa: S101
    if "owner" in roles and principal.session.role != "owner":
        raise ApiError(403, "FORBIDDEN", "Sahip rolünü yalnızca sahip yönetebilir.")


def member_role(principal: Principal, connection: Connection, user_id: UUID) -> str:
    """Üyelik değişikliklerini sıraya koyar: iki sahip birbirini aynı anda çıkaramaz."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"members:{principal.tenant_id}"]
    )
    row = connection.execute("SELECT role FROM membership WHERE user_id = %s", [user_id]).fetchone()
    if row is None:
        raise not_found()
    role: str = row[0]
    return role


def keep_an_owner(connection: Connection) -> None:
    if connection.execute("SELECT FROM membership WHERE role = 'owner'").fetchone() is None:
        raise ApiError(409, "INVALID_STATE", "Çalışma alanında en az bir sahip kalmalıdır.")


@router.get("/members")
def list_members(principal: Manager, request: Annotated[PageRequest, Depends()]) -> Page[Member]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(Member))
            .execute(f"{MEMBERS}{page_sql()}", request.parameters)
            .fetchall()
        )
    return request.page(rows)


@router.patch("/members/{user_id}")
def change_role(user_id: UUID, body: RoleChange, principal: Manager) -> Member:
    with principal.transaction() as connection:
        current = member_role(principal, connection, user_id)
        manage(principal, current, body.role)
        if current != body.role:
            connection.execute(
                "UPDATE membership SET role = %s WHERE user_id = %s", [body.role, user_id]
            )
            keep_an_owner(connection)
            # Eski yetkisiyle verdiği bağlantılar artık geçersizdir; listede de kalmaz.
            connection.execute("DELETE FROM invitation WHERE created_by = %s", [user_id])
            metadata = {"from": current, "to": body.role}
            principal.audit(connection, "member.role_changed", "user", user_id, metadata)
        member = (
            connection.cursor(row_factory=class_row(Member))
            .execute(f"{MEMBERS} WHERE id = %s", [user_id])
            .fetchone()
        )
    assert member is not None  # noqa: S101
    return member


@router.delete("/members/{user_id}", status_code=204)
def remove_member(user_id: UUID, principal: Manager, keep_api_keys: bool = False) -> None:
    """Üyelikle birlikte oturumları ve davetleri silinir, oluşturduğu anahtarlar iptal edilir."""
    with principal.transaction() as connection:
        role = member_role(principal, connection, user_id)
        manage(principal, role)
        connection.execute("DELETE FROM membership WHERE user_id = %s", [user_id])
        keep_an_owner(connection)
        if not keep_api_keys:
            revoked = connection.execute(
                "UPDATE api_key SET revoked_at = now()"
                " WHERE created_by = %s AND revoked_at IS NULL RETURNING id",
                [user_id],
            ).fetchall()
            for (key_id,) in revoked:
                principal.audit(connection, "api_key.revoked", "api_key", key_id)
        principal.audit(connection, "member.removed", "user", user_id, {"role": role})


@router.delete("/members/{user_id}/sessions", status_code=204)
def close_sessions(user_id: UUID, principal: Manager) -> None:
    """Yalnızca bu çalışma alanındaki oturumlar."""
    with principal.transaction() as connection:
        manage(principal, member_role(principal, connection, user_id))
        connection.execute("DELETE FROM session WHERE user_id = %s", [user_id])
        principal.audit(connection, "member.sessions_closed", "user", user_id)


@router.delete("/members/{user_id}/totp", status_code=204)
def reset_totp(user_id: UUID, principal: Manager) -> None:
    """Telefonunu ve kurtarma kodlarını kaybeden üye yalnızca parolasıyla girer."""
    if user_id == principal.actor_id:
        raise ApiError(409, "INVALID_STATE", "Kendinizinkini hesabınızdan kapatın.")
    with principal.transaction() as connection:
        manage(principal, member_role(principal, connection, user_id))
        alone = connection.execute(
            "SELECT auth_only_member(%s, %s)", [user_id, principal.tenant_id]
        ).fetchone()
        if alone != (True,):
            raise ApiError(
                409,
                "INVALID_STATE",
                "Bu hesap başka bir çalışma alanında da kullanılıyor; iki adımlı girişi buradan"
                " kapatılamaz.",
            )
        lock_account(connection, user_id)
        if read_factor(connection, user_id).enabled:
            write_factor(connection, user_id, Factor(None, None, 0, []))
            principal.audit(connection, "totp.reset", "user", user_id)


@router.post("/members/{user_id}/password-reset", status_code=201)
def request_password_reset(user_id: UUID, principal: Manager) -> PasswordResetCreated:
    """Yeni parolayı yönetici değil, bağlantıyı açan kişi koyar."""
    if user_id == principal.actor_id:
        raise ApiError(409, "INVALID_STATE", "Kendi parolanızı hesabınızdan değiştirin.")
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + RESET_LIFETIME
    with principal.transaction() as connection:
        manage(principal, member_role(principal, connection, user_id))
        connection.execute(
            "DELETE FROM password_reset WHERE user_id = %s OR expires_at <= now()", [user_id]
        )
        connection.execute(
            "INSERT INTO password_reset (tenant_id, user_id, token_hash, created_by, expires_at)"
            " VALUES (%s, %s, %s, %s, %s)",
            [principal.tenant_id, user_id, digest(token), principal.actor_id, expires_at],
        )
        # Kural tek yerde, fonksiyondadır: başka çalışma alanına da üye hesap sıfırlanamaz.
        usable = connection.execute("SELECT FROM auth_password_reset(%s)", [digest(token)])
        if usable.fetchone() is None:
            raise ApiError(
                409,
                "INVALID_STATE",
                "Bu hesap başka bir çalışma alanında da kullanılıyor; parolası buradan"
                " sıfırlanamaz.",
            )
        principal.audit(connection, "password.reset_requested", "user", user_id)
    return PasswordResetCreated(token=token, expires_at=expires_at)


@router.get("/invitations")
def list_invitations(
    principal: Manager, request: Annotated[PageRequest, Depends()]
) -> Page[Invitation]:
    with principal.transaction() as connection:
        rows = (
            connection.cursor(row_factory=class_row(Invitation))
            .execute(
                f"SELECT {INVITATION_COLUMNS} FROM invitation"  # noqa: S608
                f"{page_sql('expires_at > now()')}",
                request.parameters,
            )
            .fetchall()
        )
    return request.page(rows)


@router.post("/invitations", status_code=201)
def invite(body: InvitationCreate, principal: Manager) -> InvitationCreated:
    """Aynı e-postaya ikinci davet ilkinin yerine geçer."""
    manage(principal, body.role)
    token = secrets.token_urlsafe(32)
    with principal.transaction() as connection:
        connection.execute(
            "DELETE FROM invitation WHERE email = %s OR expires_at <= now()", [body.email]
        )
        principal.limit(connection, "invitation", MAX_INVITATIONS)
        member = connection.execute("SELECT FROM user_account WHERE email = %s", [body.email])
        if member.fetchone() is not None:
            raise ApiError(409, "INVALID_STATE", "Bu kişi zaten üye.")
        try:
            invitation = (
                connection.cursor(row_factory=class_row(Invitation))
                .execute(
                    "INSERT INTO invitation"  # noqa: S608
                    " (tenant_id, email, role, token_hash, created_by, expires_at)"
                    f" VALUES (%s, %s, %s, %s, %s, %s) RETURNING {INVITATION_COLUMNS}",
                    [
                        principal.tenant_id,
                        body.email,
                        body.role,
                        digest(token),
                        principal.actor_id,
                        datetime.now(UTC) + INVITATION_LIFETIME,
                    ],
                )
                .fetchone()
            )
        except psycopg.errors.UniqueViolation as error:
            raise ApiError(409, "INVALID_STATE", "Bu kişi az önce davet edildi.") from error
        assert invitation is not None  # noqa: S101
        principal.audit(
            connection, "invitation.created", "invitation", invitation.id, {"role": body.role}
        )
    return InvitationCreated(invitation=invitation, token=token)


@router.delete("/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: UUID, principal: Manager) -> None:
    with principal.transaction() as connection:
        revoked = connection.execute("DELETE FROM invitation WHERE id = %s", [invitation_id])
        if not revoked.rowcount:
            raise not_found()
        principal.audit(connection, "invitation.revoked", "invitation", invitation_id)


def make_public_router(settings: ApiSettings) -> APIRouter:
    """Oturumsuz uçlar; kimlik yerine davet belirteci geçer."""
    public = APIRouter(prefix="/v1/auth")

    def find(request: Request, token: str) -> tuple[UUID, UUID, InvitationInfo]:
        with request.app.state.pool.connection() as connection:
            row = connection.execute(
                "SELECT invitation_id, tenant_id, tenant_name, email, role"
                " FROM auth_invitation(%s)",
                [digest(token)],
            ).fetchone()
        if row is None:
            raise not_found()
        invitation_id, tenant_id, tenant_name, email, role = row
        return (
            invitation_id,
            tenant_id,
            InvitationInfo(email=email, role=role, tenant_name=tenant_name),
        )

    @public.post("/invitation")
    def describe(body: OneTimeToken, request: Request) -> InvitationInfo:
        return find(request, body.token)[2]

    @public.post("/invitation/accept", status_code=204)
    def accept(body: TokenAndPassword, request: Request) -> None:
        """Hesabı olan kişi kendi parolasıyla katılır; olmayan, yazdığı parolayla hesap açar."""
        invitation_id, tenant_id, info = find(request, body.token)
        pool = request.app.state.pool
        with pool.connection() as connection:
            account = connection.execute(
                "SELECT user_id, password_hash FROM auth_user(%s)", [info.email]
            ).fetchone()
        new_hash = None
        if account is not None:
            limiter: LoginLimiter = request.app.state.login_limiter
            limiter.attempt(client_address(request, settings.web_key), info.email)
            user_id, password_hash = account
            if not verify_password(password_hash, body.password):
                raise unauthenticated()
        else:
            check_new_password(body.password, info.email)
            user_id, new_hash = uuid4(), hash_password(body.password)
        principal = Principal(pool, tenant_id, "user", user_id)
        try:
            with principal.transaction() as connection:
                principal.limit(connection, "membership", MAX_MEMBERS)
                if new_hash is not None:
                    connection.execute(
                        "INSERT INTO user_account (id, email, password_hash) VALUES (%s, %s, %s)",
                        [user_id, info.email, new_hash],
                    )
                connection.execute(
                    "INSERT INTO membership (tenant_id, user_id, role) VALUES (%s, %s, %s)",
                    [tenant_id, user_id, info.role],
                )
                used = connection.execute("DELETE FROM invitation WHERE id = %s", [invitation_id])
                if not used.rowcount:  # arada iptal edildi
                    raise not_found()
                principal.audit(connection, "member.joined", "user", user_id, {"role": info.role})
        except (psycopg.errors.UniqueViolation, psycopg.errors.InsufficientPrivilege) as error:
            # Aynı anda ikinci kabul veya iptal; davet artık geçerli değildir.
            raise not_found() from error

    def find_reset(connection: Connection, token: str) -> tuple[UUID, UUID, str, UUID, str]:
        row = connection.execute(
            "SELECT reset_id, tenant_id, tenant_name, user_id, email FROM auth_password_reset(%s)",
            [digest(token)],
        ).fetchone()
        if row is None:
            raise not_found()
        reset_id, tenant_id, tenant_name, user_id, email = row
        return reset_id, tenant_id, tenant_name, user_id, email

    @public.post("/password-reset")
    def describe_reset(body: OneTimeToken, request: Request) -> PasswordResetInfo:
        with request.app.state.pool.connection() as connection:
            _, _, tenant_name, _, email = find_reset(connection, body.token)
        return PasswordResetInfo(email=email, tenant_name=tenant_name)

    @public.post("/password-reset/accept", status_code=204)
    def reset_password(body: TokenAndPassword, request: Request) -> None:
        pool = request.app.state.pool
        with pool.connection() as connection:
            _, tenant_id, _, user_id, email = find_reset(connection, body.token)
        check_new_password(body.password, email)
        new_hash = hash_password(body.password)
        principal = Principal(pool, tenant_id, "user", user_id)
        with principal.transaction() as connection:
            connection.execute(
                "SELECT FROM user_account WHERE id = %s FOR NO KEY UPDATE", [user_id]
            )
            # Aynı anda ikinci kullanım veya arada değişen yetki: kilitten sonra yeniden sorulur.
            reset_id = find_reset(connection, body.token)[0]
            connection.execute("DELETE FROM password_reset WHERE id = %s", [reset_id])
            set_password(connection, user_id, new_hash)
            principal.audit(connection, "password.reset", "user", user_id)

    return public
