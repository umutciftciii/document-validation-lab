"""Silinen ve süresi dolan belgenin kalıcı temizliği.

Belgenin satırı kimliğiyle kalır: 410 yanıtı ve kullanım kaydı ona bağlıdır. İçeriği silinir.
Temizlikçi, sırası gelen belgenin yalnızca kimliğini ve tarihlerini görür.
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE document ADD COLUMN purged_at timestamptz,
          ADD CHECK (purged_at IS NULL OR deleted_at IS NOT NULL);
        CREATE INDEX document_unpurged ON document (expires_at) WHERE purged_at IS NULL;
        GRANT UPDATE (sha256, purged_at) ON document TO docflow_app;
        CREATE POLICY dispatcher ON document FOR SELECT TO docflow_dispatcher USING (true);
        GRANT SELECT (id, tenant_id, expires_at, deleted_at, purged_at) ON document
          TO docflow_dispatcher;
        GRANT SELECT (document_id) ON processing_job TO docflow_dispatcher;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE SELECT (document_id) ON processing_job FROM docflow_dispatcher;
        REVOKE ALL ON document FROM docflow_dispatcher;
        DROP POLICY dispatcher ON document;
        REVOKE UPDATE (sha256) ON document FROM docflow_app;
        ALTER TABLE document DROP COLUMN purged_at;
    """)
