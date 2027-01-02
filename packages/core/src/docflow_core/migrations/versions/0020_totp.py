"""İki adımlı giriş (TEC-107). Hesap tenant'lar üstü olduğu için sütunlar `user_account`'tadır.

Uygulama rolü yalnızca açık olup olmadığını okur; gizli değeri `auth_totp` ile alır ve çözmek için
API'deki anahtar gerekir.
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

WRITTEN = "totp_secret_ciphertext, totp_enabled_at, totp_last_step, totp_recovery_hashes"
FUNCTIONS = {
    "auth_totp(uuid)": """
CREATE FUNCTION auth_totp(p_user_id uuid)
RETURNS TABLE (secret_ciphertext bytea, enabled_at timestamptz, last_step bigint,
  recovery_hashes bytea[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT u.totp_secret_ciphertext, u.totp_enabled_at, u.totp_last_step, u.totp_recovery_hashes
  FROM public.user_account u WHERE u.id = p_user_id;
END""",
    # Askıdaki çalışma alanı da sayılır: yönetici başka alanın üyesinin korumasını kaldıramaz.
    "auth_only_member(uuid, uuid)": """
CREATE FUNCTION auth_only_member(p_user_id uuid, p_tenant_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT NOT EXISTS (SELECT FROM public.membership m
    WHERE m.user_id = p_user_id AND m.tenant_id <> p_tenant_id);
END""",
}


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(f"""
        ALTER TABLE user_account
          ADD COLUMN totp_secret_ciphertext bytea,
          ADD COLUMN totp_enabled_at timestamptz,
          ADD COLUMN totp_last_step bigint NOT NULL DEFAULT 0,
          ADD COLUMN totp_recovery_hashes bytea[] NOT NULL DEFAULT '{{}}',
          ADD CHECK (totp_enabled_at IS NULL OR totp_secret_ciphertext IS NOT NULL);
        GRANT SELECT (totp_enabled_at), UPDATE ({WRITTEN}) ON user_account TO docflow_app;
        GRANT SELECT ({WRITTEN}) ON user_account TO docflow_auth;
        GRANT CREATE ON SCHEMA public TO docflow_auth;
    """)
    for name, definition in FUNCTIONS.items():
        connection.exec_driver_sql(definition)
        connection.exec_driver_sql(f"""
            REVOKE ALL ON FUNCTION {name} FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION {name} TO docflow_app;
            ALTER FUNCTION {name} OWNER TO docflow_auth;
        """)
    connection.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM docflow_auth")


def downgrade() -> None:
    connection = op.get_bind()
    for name in FUNCTIONS:
        connection.exec_driver_sql(f"DROP FUNCTION {name}")
    connection.exec_driver_sql("""
        ALTER TABLE user_account DROP COLUMN totp_secret_ciphertext, DROP COLUMN totp_enabled_at,
          DROP COLUMN totp_last_step, DROP COLUMN totp_recovery_hashes;
    """)
