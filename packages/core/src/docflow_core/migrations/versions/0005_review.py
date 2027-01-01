"""Düzeltme geçmişi ve kararın açıklaması.

Geçmiş yalnızca eklenir; uygulama kaydı değiştiremez. Değerler kişisel veri olabildiği için
belgenin sonucu silinirken geçmişi de silinebilir.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        CREATE TABLE review_change (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          document_id uuid NOT NULL,
          revision integer NOT NULL CHECK (revision >= 2),
          path text NOT NULL,
          old_value jsonb CHECK (jsonb_typeof(old_value) <> 'null'),
          new_value jsonb CHECK (jsonb_typeof(new_value) <> 'null'),
          actor_type text NOT NULL CHECK (actor_type IN ('user', 'api_key')),
          actor_id uuid NOT NULL,
          reason text CHECK (length(reason) <= 500),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, document_id, revision, path),
          FOREIGN KEY (tenant_id, document_id, revision)
            REFERENCES extraction (tenant_id, document_id, revision) ON DELETE CASCADE
        );
        CREATE INDEX ON review_change (tenant_id, document_id, created_at DESC, id DESC);
        ALTER TABLE review_change ENABLE ROW LEVEL SECURITY;
        ALTER TABLE review_change FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON review_change
          USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
        GRANT SELECT, INSERT, DELETE ON review_change TO docflow_app;
        ALTER TABLE extraction ADD COLUMN decision_reason text
          CHECK (length(decision_reason) <= 500);
        GRANT UPDATE (decision_reason) ON extraction TO docflow_app;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE UPDATE (decision_reason) ON extraction FROM docflow_app;
        ALTER TABLE extraction DROP COLUMN decision_reason;
        DROP TABLE review_change;
    """)
