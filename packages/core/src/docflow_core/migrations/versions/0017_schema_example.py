"""Belge tanıtma: şemanın onaylanmış örnekleri (TEC-99).

Örnek, belgenin metnini ve değerlerini taşır; bu yüzden belgesiyle birlikte silinir.
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        CREATE TABLE schema_example (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          schema_version_id uuid NOT NULL,
          document_id uuid NOT NULL,
          layout text NOT NULL CHECK (length(layout) BETWEEN 1 AND 12000),
          answer jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, document_id),
          FOREIGN KEY (tenant_id, schema_version_id) REFERENCES document_schema (tenant_id, id),
          FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id)
        );
        CREATE INDEX ON schema_example (tenant_id, schema_version_id, created_at DESC, id DESC);
        ALTER TABLE schema_example ENABLE ROW LEVEL SECURITY;
        ALTER TABLE schema_example FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON schema_example
          USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
        GRANT SELECT, INSERT, DELETE ON schema_example TO docflow_app;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE schema_example")
