"""Davet. Satır yalnızca bekleyen davettir: kabul, iptal ve yenileme onu siler.

Yetki yükselmez: hesabı uygulama rolü açar, ama yalnızca bağlamdaki tenant'ın davet ettiği
e-posta için. Belirtecin hangi davete ait olduğunu `docflow_auth` fonksiyonu söyler (ADR-012).
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("""
        ALTER TABLE membership ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
        CREATE TABLE invitation (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          email text NOT NULL CHECK (email = lower(email)),
          role text NOT NULL
            CHECK (role IN ('owner', 'admin', 'reviewer', 'developer', 'viewer')),
          token_hash bytea NOT NULL UNIQUE,
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          UNIQUE (tenant_id, email),
          -- Davet edenin üyeliği silinince daveti de düşer.
          FOREIGN KEY (tenant_id, created_by) REFERENCES membership ON DELETE CASCADE
        );
        CREATE INDEX ON invitation (tenant_id, created_by);
        ALTER TABLE invitation ENABLE ROW LEVEL SECURITY;
        ALTER TABLE invitation FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON invitation
          USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
        GRANT SELECT (id, tenant_id, email, role, created_by, created_at, expires_at),
          INSERT, DELETE ON invitation TO docflow_app;
        CREATE POLICY invited ON user_account FOR INSERT TO docflow_app
          WITH CHECK (EXISTS (SELECT FROM invitation i WHERE i.email = user_account.email
            AND i.tenant_id = current_tenant_id() AND i.expires_at > now()));
        GRANT INSERT (id, email, password_hash) ON user_account TO docflow_app;

        GRANT SELECT (id, tenant_id, email, role, token_hash, created_by, expires_at)
          ON invitation TO docflow_auth;
        CREATE POLICY authentication ON invitation FOR SELECT TO docflow_auth USING (true);
        GRANT CREATE ON SCHEMA public TO docflow_auth;
    """)
    # Davet edenin yetkisi düştüyse bağlantı da geçersizdir.
    connection.exec_driver_sql("""
CREATE FUNCTION auth_invitation(p_token_hash bytea)
RETURNS TABLE (invitation_id uuid, tenant_id uuid, tenant_name text, email text, role text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT i.id, t.id, t.name, i.email, i.role
  FROM public.invitation i
  JOIN public.tenant t ON t.id = i.tenant_id
  JOIN public.membership m ON m.tenant_id = i.tenant_id AND m.user_id = i.created_by
  WHERE i.token_hash = p_token_hash AND i.expires_at > now() AND t.status = 'active'
    AND (m.role = 'owner' OR (m.role = 'admin' AND i.role <> 'owner'));
END""")
    connection.exec_driver_sql("""
        REVOKE ALL ON FUNCTION auth_invitation(bytea) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_invitation(bytea) TO docflow_app;
        ALTER FUNCTION auth_invitation(bytea) OWNER TO docflow_auth;
        REVOKE CREATE ON SCHEMA public FROM docflow_auth;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        DROP FUNCTION auth_invitation(bytea);
        REVOKE INSERT (id, email, password_hash) ON user_account FROM docflow_app;
        DROP POLICY invited ON user_account;
        DROP TABLE invitation;
        ALTER TABLE membership DROP COLUMN created_at;
    """)
