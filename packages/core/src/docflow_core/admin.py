"""İşletim komutları: ilk çalışma alanı ve kilitlenen sahip. Tablo sahibi rolle çalışır.

python -m docflow_core.admin create-workspace <ad> <sahibin e-postası> <invoice.v1.json>
python -m docflow_core.admin reset-password <e-posta>
python -m docflow_core.admin reset-totp <e-posta>

Parola istenmez ve yazdırılmaz: kişi, çıktıdaki tek kullanımlık bağlantıyla kendi parolasını koyar.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg

from docflow_core.db import tenant_transaction
from docflow_core.seed import install_invoices

LIFETIME = timedelta(days=3)


def create_workspace(
    connection: psycopg.Connection[Any], name: str, email: str, definition: dict[str, Any]
) -> str | None:
    """Parola bağlantısının belirteci. Kişinin parolalı hesabı varsa None: kendisininkiyle girer."""
    name, email = name.strip(), email.strip().lower()
    if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("ad boş olamaz ve e-posta geçerli olmalıdır")
    tenant_id = uuid4()
    with tenant_transaction(connection, tenant_id):
        same = connection.execute("SELECT FROM tenant WHERE name = %s", [name]).fetchone()
        if same is not None:
            raise ValueError("bu adda bir çalışma alanı var")
        connection.execute("INSERT INTO tenant (id, name) VALUES (%s, %s)", [tenant_id, name])
        connection.execute(
            "INSERT INTO user_account (id, email) VALUES (%s, %s) ON CONFLICT (email) DO NOTHING",
            [uuid4(), email],
        )
        row = connection.execute(
            "SELECT id, password_hash IS NOT NULL FROM user_account WHERE email = %s", [email]
        ).fetchone()
        assert row is not None  # noqa: S101
        user_id, has_password = row
        connection.execute(
            "INSERT INTO membership (tenant_id, user_id, role) VALUES (%s, %s, 'owner')",
            [tenant_id, user_id],
        )
        install_invoices(connection, tenant_id, definition, uuid4(), uuid4())
        audit(connection, tenant_id, "tenant.created", "tenant", tenant_id)
        return None if has_password else password_link(connection, tenant_id, user_id)


def reset_password(connection: psycopg.Connection[Any], email: str) -> str:
    """Yöneticinin sıfırlayamadığı hesaplar için: tek sahip veya birden çok alanın üyesi."""
    user_id, tenant_id = find_account(connection, email)
    with tenant_transaction(connection, tenant_id):
        audit(connection, tenant_id, "password.reset_requested", "user", user_id)
        return password_link(connection, tenant_id, user_id)


def reset_totp(connection: psycopg.Connection[Any], email: str) -> None:
    """Telefonunu ve kurtarma kodlarını kaybeden, yöneticinin açamadığı hesaplar için."""
    user_id, tenant_id = find_account(connection, email)
    with tenant_transaction(connection, tenant_id):
        connection.execute(
            "UPDATE user_account SET totp_secret_ciphertext = NULL, totp_enabled_at = NULL,"
            " totp_last_step = 0, totp_recovery_hashes = '{}' WHERE id = %s",
            [user_id],
        )
        audit(connection, tenant_id, "totp.reset", "user", user_id)


def find_account(connection: psycopg.Connection[Any], email: str) -> tuple[UUID, UUID]:
    """Hesap ve üyesi olduğu etkin çalışma alanlarından biri."""
    with connection.transaction():
        connection.execute("SET LOCAL ROLE docflow_auth")  # tenant bilinmeden arayabilen rol
        row = connection.execute(
            "SELECT u.user_id, t.tenant_id FROM auth_user(%s) u, auth_tenants(u.user_id) t LIMIT 1",
            [email.strip().lower()],
        ).fetchone()
    if row is None:
        raise ValueError("etkin bir çalışma alanına üye böyle bir hesap yok")
    user_id, tenant_id = row
    return user_id, tenant_id


def password_link(connection: psycopg.Connection[Any], tenant_id: UUID, user_id: UUID) -> str:
    token = secrets.token_urlsafe(32)
    connection.execute("DELETE FROM password_reset WHERE user_id = %s", [user_id])
    connection.execute(
        "INSERT INTO password_reset (tenant_id, user_id, token_hash, created_by, expires_at)"
        " VALUES (%s, %s, %s, %s, now() + %s)",
        [tenant_id, user_id, hashlib.sha256(token.encode()).digest(), user_id, LIFETIME],
    )
    return token


def audit(
    connection: psycopg.Connection[Any], tenant_id: UUID, action: str, kind: str, target: UUID
) -> None:
    connection.execute(
        "INSERT INTO audit_event (tenant_id, actor_type, action, object_type, object_id)"
        " VALUES (%s, 'system', %s, %s, %s)",
        [tenant_id, action, kind, target],
    )


def main(arguments: list[str]) -> int:
    url = os.environ["DOCFLOW_MIGRATION_DATABASE_URL"]
    try:
        with psycopg.connect(url, autocommit=True) as connection:
            match arguments:
                case ["create-workspace", name, email, schema]:
                    definition = json.loads(Path(schema).read_text(encoding="utf-8"))
                    token = create_workspace(connection, name, email, definition)
                case ["reset-password", email]:
                    token = reset_password(connection, email)
                case ["reset-totp", email]:
                    reset_totp(connection, email)
                    print(
                        "Hazır. Kişi yalnızca parolasıyla girer ve iki adımlı girişi yeniden açar."
                    )
                    return 0
                case _:
                    print(__doc__, file=sys.stderr)
                    return 2
    except ValueError as error:
        print(f"Yapılmadı: {error}.", file=sys.stderr)
        return 1
    if token is None:
        print("Hazır. Kişinin hesabı var; kendi parolasıyla girer.")
    else:
        print(f"Hazır. {LIFETIME.days} gün geçerli, tek kullanımlık: <site adresi>/parola#{token}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
