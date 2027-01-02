"""Parola değiştirme ve sıfırlama bağlantısı (ADR-012).

Hesap tenant'lar üstü, oturum tenant'a bağlıdır. Parola değişince öbür tenant'lardaki oturumların
da düşmesi için hesapta bir zaman durur: ondan önce açılan oturum ve verilen bağlantı geçersizdir.
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

AUTH_SESSION = """
CREATE OR REPLACE FUNCTION auth_session(p_token_hash bytea)
RETURNS TABLE (session_id uuid, user_id uuid, email text, tenant_id uuid, tenant_name text,
  role text, expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT s.id, u.id, u.email, t.id, t.name, m.role, s.expires_at
  FROM public.session s
  JOIN public.membership m ON m.tenant_id = s.tenant_id AND m.user_id = s.user_id
  JOIN public.user_account u ON u.id = s.user_id
  JOIN public.tenant t ON t.id = s.tenant_id
  WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
    AND t.status = 'active'%s;
END"""


def replace_auth_session(condition: str) -> None:
    """Fonksiyonu yalnızca sahibi değiştirebilir; şemadaki CREATE yetkisi hemen geri alınır."""
    connection = op.get_bind()
    connection.exec_driver_sql("""
        GRANT CREATE ON SCHEMA public TO docflow_auth;
        SET LOCAL ROLE docflow_auth;
    """)
    connection.exec_driver_sql(AUTH_SESSION % condition)
    connection.exec_driver_sql("RESET ROLE; REVOKE CREATE ON SCHEMA public FROM docflow_auth")


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("""
        ALTER TABLE user_account
          ADD COLUMN sessions_valid_after timestamptz NOT NULL DEFAULT '-infinity';
        GRANT UPDATE (password_hash, sessions_valid_after) ON user_account TO docflow_app;
        CREATE TABLE password_reset (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          user_id uuid NOT NULL,
          token_hash bytea NOT NULL UNIQUE,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          UNIQUE (tenant_id, user_id),
          FOREIGN KEY (tenant_id, user_id) REFERENCES membership ON DELETE CASCADE,
          FOREIGN KEY (tenant_id, created_by) REFERENCES membership ON DELETE CASCADE
        );
        CREATE INDEX ON password_reset (tenant_id, created_by);
        ALTER TABLE password_reset ENABLE ROW LEVEL SECURITY;
        ALTER TABLE password_reset FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON password_reset
          USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
        GRANT SELECT (id, tenant_id, user_id, created_by, created_at, expires_at),
          INSERT, DELETE ON password_reset TO docflow_app;

        GRANT SELECT (created_at) ON session TO docflow_auth;
        GRANT SELECT (sessions_valid_after) ON user_account TO docflow_auth;
        GRANT SELECT ON password_reset TO docflow_auth;
        CREATE POLICY authentication ON password_reset FOR SELECT TO docflow_auth USING (true);
    """)
    replace_auth_session(" AND s.created_at >= u.sessions_valid_after")
    # Yönetici yalnızca kendi çalışma alanına ait hesabı sıfırlar; yoksa kişinin üye olduğu öbür
    # çalışma alanına girebilirdi. Kişinin kendi adına açılan kaydı yalnızca işletim komutu yazar.
    connection.exec_driver_sql("""
CREATE FUNCTION auth_password_reset(p_token_hash bytea)
RETURNS TABLE (reset_id uuid, tenant_id uuid, tenant_name text, user_id uuid, email text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT r.id, t.id, t.name, u.id, u.email
  FROM public.password_reset r
  JOIN public.tenant t ON t.id = r.tenant_id
  JOIN public.user_account u ON u.id = r.user_id
  JOIN public.membership target ON target.tenant_id = r.tenant_id AND target.user_id = r.user_id
  JOIN public.membership giver ON giver.tenant_id = r.tenant_id AND giver.user_id = r.created_by
  WHERE r.token_hash = p_token_hash AND r.expires_at > now() AND t.status = 'active'
    AND r.created_at >= u.sessions_valid_after
    AND (r.created_by = r.user_id OR (
      (giver.role = 'owner' OR (giver.role = 'admin' AND target.role <> 'owner'))
      AND NOT EXISTS (SELECT FROM public.membership other
        WHERE other.user_id = r.user_id AND other.tenant_id <> r.tenant_id)));
END""")
    connection.exec_driver_sql("""
        REVOKE ALL ON FUNCTION auth_password_reset(bytea) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_password_reset(bytea) TO docflow_app;
        GRANT CREATE ON SCHEMA public TO docflow_auth;
        ALTER FUNCTION auth_password_reset(bytea) OWNER TO docflow_auth;
        REVOKE CREATE ON SCHEMA public FROM docflow_auth;
    """)


def downgrade() -> None:
    connection = op.get_bind()
    replace_auth_session("")
    # Eski sürüm zamanı bilmez; düşürülmüş oturumlar geri gelmesin diye hepsi kapanır.
    connection.exec_driver_sql("""
        TRUNCATE session;
        DROP FUNCTION auth_password_reset(bytea);
        DROP TABLE password_reset;
        REVOKE SELECT (created_at) ON session FROM docflow_auth;
        REVOKE UPDATE (password_hash, sessions_valid_after) ON user_account FROM docflow_app;
        ALTER TABLE user_account DROP COLUMN sessions_valid_after;
    """)
