"""Kimlik doğrulama: tenant bilinmeden yapılan dört arama (ADR-012).

Uygulama rolü RLS nedeniyle tenant'ı bilmeden oturum, anahtar veya kullanıcı bulamaz. Aramaları
girişi olmayan `docflow_auth` rolünün SECURITY DEFINER fonksiyonları yapar; uygulama yalnızca
bunları çağırabilir ve elindeki belirtecin, anahtarın veya e-postanın karşılığını alır.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

AUTH_GRANTS = {
    "tenant": "id, name, status",
    "user_account": "id, email, password_hash",
    "membership": "tenant_id, user_id, role",
    "session": "id, tenant_id, user_id, token_hash, expires_at, revoked_at",
    "api_key": "id, tenant_id, prefix, secret_hash, scopes, expires_at, revoked_at",
}
FUNCTIONS = {
    "auth_user(text)": """
CREATE FUNCTION auth_user(p_email text)
RETURNS TABLE (user_id uuid, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT u.id, u.password_hash FROM public.user_account u WHERE u.email = p_email;
END""",
    "auth_tenants(uuid)": """
CREATE FUNCTION auth_tenants(p_user_id uuid)
RETURNS TABLE (tenant_id uuid, name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT t.id, t.name FROM public.membership m JOIN public.tenant t ON t.id = m.tenant_id
  WHERE m.user_id = p_user_id AND t.status = 'active' ORDER BY t.name, t.id;
END""",
    "auth_session(bytea)": """
CREATE FUNCTION auth_session(p_token_hash bytea)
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
    AND t.status = 'active';
END""",
    "auth_api_key(text, bytea)": """
CREATE FUNCTION auth_api_key(p_prefix text, p_secret_hash bytea)
RETURNS TABLE (api_key_id uuid, tenant_id uuid, scopes text[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
BEGIN ATOMIC
  SELECT k.id, k.tenant_id, k.scopes
  FROM public.api_key k JOIN public.tenant t ON t.id = k.tenant_id
  WHERE k.prefix = p_prefix AND k.secret_hash = p_secret_hash AND k.revoked_at IS NULL
    AND (k.expires_at IS NULL OR k.expires_at > now()) AND t.status = 'active';
END""",
}


def upgrade() -> None:
    connection = op.get_bind()
    # CSRF belirteci oturum belirtecinden türetilir; ayrıca saklanmaz.
    connection.exec_driver_sql("ALTER TABLE session DROP COLUMN csrf_hash")
    for table, columns in AUTH_GRANTS.items():
        connection.exec_driver_sql(f"GRANT SELECT ({columns}) ON {table} TO docflow_auth")
        connection.exec_driver_sql(
            f"CREATE POLICY authentication ON {table} FOR SELECT TO docflow_auth USING (true)"
        )
    # Sahiplik devri için hedef rolün şemada CREATE yetkisi gerekir; hemen geri alınır.
    connection.exec_driver_sql("GRANT CREATE ON SCHEMA public TO docflow_auth")
    for signature, body in FUNCTIONS.items():
        connection.exec_driver_sql(body)
        connection.exec_driver_sql(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        connection.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {signature} TO docflow_app")
        connection.exec_driver_sql(f"ALTER FUNCTION {signature} OWNER TO docflow_auth")
    connection.exec_driver_sql("REVOKE CREATE ON SCHEMA public FROM docflow_auth")


def downgrade() -> None:
    connection = op.get_bind()
    for signature in FUNCTIONS:
        connection.exec_driver_sql(f"DROP FUNCTION {signature}")
    for table, columns in AUTH_GRANTS.items():
        connection.exec_driver_sql(f"DROP POLICY authentication ON {table}")
        connection.exec_driver_sql(f"REVOKE SELECT ({columns}) ON {table} FROM docflow_auth")  # noqa: S608
    # Eski sürüm csrf_hash ister; açık oturumlar düşer, kullanıcılar yeniden giriş yapar.
    connection.exec_driver_sql("TRUNCATE session")
    connection.exec_driver_sql("ALTER TABLE session ADD COLUMN csrf_hash bytea NOT NULL")
