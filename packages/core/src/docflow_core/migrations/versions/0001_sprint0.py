"""Sprint 0 tabloları, RLS ve yetkiler (docs/03-VERI-MODELI.md)."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = """
CREATE FUNCTION current_tenant_id() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
RETURN nullif(current_setting('docflow.tenant_id', true), '')::uuid;

CREATE TABLE tenant (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
  retention_default_days integer NOT NULL DEFAULT 30 CHECK (retention_default_days > 0),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_account (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL CHECK (email = lower(email)),
  password_hash text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (email)
);

CREATE TABLE membership (
  tenant_id uuid NOT NULL REFERENCES tenant,
  user_id uuid NOT NULL REFERENCES user_account,
  role text NOT NULL CHECK (role IN ('owner', 'admin', 'reviewer', 'developer', 'viewer')),
  PRIMARY KEY (tenant_id, user_id)
);
CREATE INDEX ON membership (user_id);

CREATE TABLE session (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  user_id uuid NOT NULL,
  token_hash bytea NOT NULL UNIQUE,
  csrf_hash bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  UNIQUE (tenant_id, id),
  -- Üyelik silinince oturum da düşer.
  FOREIGN KEY (tenant_id, user_id) REFERENCES membership ON DELETE CASCADE
);
CREATE INDEX ON session (tenant_id, user_id);

CREATE TABLE api_key (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  name text NOT NULL,
  prefix text NOT NULL UNIQUE,
  secret_hash bytea NOT NULL,
  scopes text[] NOT NULL CHECK (cardinality(scopes) > 0 AND scopes <@ ARRAY[
    'documents:read', 'documents:write', 'results:read', 'reviews:write', 'flows:read',
    'flows:write', 'schemas:read', 'schemas:write', 'webhooks:manage']),
  created_by uuid REFERENCES user_account,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  revoked_at timestamptz,
  last_used_at timestamptz,
  UNIQUE (tenant_id, id)
);

CREATE TABLE document_schema (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  name text NOT NULL,
  version integer NOT NULL CHECK (version >= 1),
  document_type text NOT NULL,
  definition jsonb NOT NULL,
  published_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, name, version)
);

CREATE TABLE flow (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
  active_schema_version_id uuid NOT NULL,
  -- Otomatik onay kapalıdır (DEC-14).
  review_policy jsonb NOT NULL DEFAULT '{"auto_approve": false}'
    CHECK (review_policy = '{"auto_approve": false}'::jsonb),
  retention_days integer CHECK (retention_days > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, active_schema_version_id) REFERENCES document_schema (tenant_id, id)
);

CREATE TABLE document (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  flow_id uuid NOT NULL,
  filename text NOT NULL,
  mime_type text NOT NULL CHECK (mime_type IN ('application/pdf', 'image/jpeg', 'image/png')),
  byte_size bigint NOT NULL CHECK (byte_size > 0),
  sha256 bytea NOT NULL CHECK (length(sha256) = 32),
  object_key text NOT NULL UNIQUE,
  page_count integer CHECK (page_count > 0),
  status text NOT NULL DEFAULT 'queued' CHECK (status IN (
    'queued', 'processing', 'needs_review', 'approved', 'rejected', 'failed')),
  document_type text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  deleted_at timestamptz,
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, flow_id) REFERENCES flow (tenant_id, id)
);
CREATE INDEX ON document (tenant_id, status, created_at DESC);
CREATE INDEX ON document (tenant_id, created_at DESC, id);
CREATE INDEX ON document (expires_at) WHERE deleted_at IS NULL;

CREATE TABLE processing_job (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  document_id uuid NOT NULL,
  attempt integer NOT NULL CHECK (attempt >= 1),
  status text NOT NULL DEFAULT 'queued' CHECK (status IN (
    'queued', 'running', 'succeeded', 'failed', 'cancelled')),
  stage text CHECK (stage IN ('preprocessing', 'ocr', 'classifying', 'extracting', 'validating')),
  error_code text,
  versions jsonb,
  locked_until timestamptz,
  started_at timestamptz,
  finished_at timestamptz,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, document_id, attempt),
  FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id)
);
CREATE INDEX ON processing_job (locked_until) WHERE status = 'running';

CREATE TABLE extraction (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  document_id uuid NOT NULL,
  job_id uuid NOT NULL,
  schema_version_id uuid NOT NULL,
  revision integer NOT NULL CHECK (revision >= 1),
  status text NOT NULL CHECK (status IN ('needs_review', 'approved', 'rejected')),
  reasons text[] NOT NULL DEFAULT '{}',
  raw_output jsonb,
  created_by uuid REFERENCES user_account,
  created_at timestamptz NOT NULL DEFAULT now(),
  verified_at timestamptz,
  verified_by uuid REFERENCES user_account,
  CHECK ((status = 'approved') = (verified_at IS NOT NULL)),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, document_id, revision),
  FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id),
  FOREIGN KEY (tenant_id, job_id) REFERENCES processing_job (tenant_id, id),
  FOREIGN KEY (tenant_id, schema_version_id) REFERENCES document_schema (tenant_id, id)
);

CREATE TABLE extracted_field (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  extraction_id uuid NOT NULL,
  path text NOT NULL,
  value_type text NOT NULL CHECK (value_type IN (
    'string', 'decimal', 'integer', 'date', 'currency', 'boolean')),
  value jsonb CHECK (jsonb_typeof(value) <> 'null'),
  raw_value text,
  missing_reason text CHECK (missing_reason IN (
    'not_found', 'illegible', 'not_applicable', 'extraction_failed')),
  confidence numeric CHECK (confidence BETWEEN 0 AND 1),
  evidence_source text CHECK (evidence_source IN (
    'text_layer', 'ocr', 'qr_code', 'structured', 'manual')),
  page integer CHECK (page >= 1),
  bbox numeric[] CHECK (cardinality(bbox) = 4),
  excerpt text CHECK (length(excerpt) <= 500),
  validation jsonb NOT NULL,
  -- Değer yoksa neden zorunlu, değer varsa neden yasak; kanıtsız alan uydurulamaz.
  CHECK ((value IS NULL) = (missing_reason IS NOT NULL)),
  CHECK (value IS NOT NULL OR evidence_source IS NULL),
  CHECK (evidence_source IS NOT NULL OR (page IS NULL AND bbox IS NULL AND excerpt IS NULL)),
  UNIQUE (tenant_id, extraction_id, path),
  FOREIGN KEY (tenant_id, extraction_id) REFERENCES extraction (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE outbox_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  topic text NOT NULL,
  payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  dispatched_at timestamptz,
  attempts integer NOT NULL DEFAULT 0
);
CREATE INDEX ON outbox_event (created_at) WHERE dispatched_at IS NULL;

CREATE TABLE idempotency_record (
  tenant_id uuid NOT NULL REFERENCES tenant,
  endpoint text NOT NULL,
  key text NOT NULL,
  request_hash bytea NOT NULL,
  response_status integer,
  response_body jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, endpoint, key)
);
CREATE INDEX ON idempotency_record (expires_at);

CREATE TABLE audit_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  actor_type text NOT NULL CHECK (actor_type IN ('user', 'api_key', 'system')),
  actor_id uuid,
  action text NOT NULL,
  object_type text NOT NULL,
  object_id uuid,
  metadata jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON audit_event (tenant_id, created_at DESC, id);

CREATE TABLE usage_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenant,
  document_id uuid NOT NULL,
  pages integer NOT NULL CHECK (pages >= 0),
  ocr_backend text,
  extractor_backend text,
  tokens_in bigint,
  tokens_out bigint,
  estimated_cost numeric,
  currency text,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id)
);
CREATE INDEX ON usage_event (tenant_id, recorded_at DESC);
"""

# Tablo → uygulama rolünün yetkileri. Yazılmayan yetki yoktur.
APP_GRANTS = {
    "tenant": "SELECT",
    "user_account": "SELECT (id, email, created_at)",
    "membership": "SELECT, INSERT, UPDATE (role), DELETE",
    "session": "SELECT, INSERT, UPDATE (expires_at, revoked_at), DELETE",
    "api_key": "SELECT, INSERT, UPDATE (revoked_at, last_used_at)",
    "document_schema": "SELECT, INSERT, UPDATE (published_at)",
    "flow": "SELECT, INSERT, UPDATE (name, status, active_schema_version_id, retention_days)",
    "document": (
        "SELECT, INSERT, UPDATE (filename, page_count, status, document_type, updated_at,"
        " expires_at, deleted_at)"
    ),
    "processing_job": (
        "SELECT, INSERT, UPDATE (status, stage, error_code, versions, locked_until, started_at,"
        " finished_at)"
    ),
    # Revizyon değişmez; yalnızca karar işlenir.
    "extraction": "SELECT, INSERT, UPDATE (status, verified_at, verified_by), DELETE",
    "extracted_field": "SELECT, INSERT, DELETE",
    "outbox_event": "INSERT",
    "idempotency_record": "SELECT, INSERT, UPDATE (response_status, response_body), DELETE",
    "audit_event": "SELECT, INSERT",
    "usage_event": "SELECT, INSERT",
}
TENANT_TABLES = [name for name in APP_GRANTS if name not in {"tenant", "user_account"}]


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(TABLES)
    # Bağlam yoksa current_tenant_id() NULL'dır ve hiçbir satır eşleşmez.
    for table in TENANT_TABLES:
        connection.exec_driver_sql(
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;"
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = current_tenant_id())"
            " WITH CHECK (tenant_id = current_tenant_id());"
        )
    # Bu iki tabloyu sahibi yönetir; uygulama yalnızca kendi tenant'ını ve üyelerini görür.
    connection.exec_driver_sql("""
        ALTER TABLE tenant ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON tenant USING (id = current_tenant_id());
        ALTER TABLE user_account ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON user_account USING (EXISTS (
          SELECT FROM membership m
          WHERE m.user_id = user_account.id AND m.tenant_id = current_tenant_id()));
    """)
    for table, grants in APP_GRANTS.items():
        connection.exec_driver_sql(f"GRANT {grants} ON {table} TO docflow_app")
    # Gönderici ve kilit tarayıcısı tenant'lar üstüdür; belge ve sonuç göremez.
    connection.exec_driver_sql("""
        CREATE POLICY dispatcher ON outbox_event TO docflow_dispatcher USING (true);
        GRANT SELECT, UPDATE (dispatched_at, attempts) ON outbox_event TO docflow_dispatcher;
        CREATE POLICY dispatcher ON processing_job FOR SELECT TO docflow_dispatcher USING (true);
        GRANT SELECT (id, tenant_id, status, locked_until) ON processing_job TO docflow_dispatcher;
    """)


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("DROP POLICY tenant_isolation ON user_account")  # membership'e bağlı
    for table in reversed(APP_GRANTS):
        connection.exec_driver_sql(f"DROP TABLE {table}")
    connection.exec_driver_sql("DROP FUNCTION current_tenant_id()")
