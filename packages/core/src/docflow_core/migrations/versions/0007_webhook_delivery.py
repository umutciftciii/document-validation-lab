"""Teslimat denemesinin kilidi ve göndericinin yetkisi.

Gönderici yalnızca vadesi gelen denemenin kimliğini görür; adresi ve gizli değeri göremez.
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE webhook_delivery
          ADD COLUMN dispatched_at timestamptz,
          ADD COLUMN locked_until timestamptz;
        GRANT UPDATE (locked_until) ON webhook_delivery TO docflow_app;
        CREATE POLICY dispatcher ON webhook_delivery TO docflow_dispatcher USING (true);
        GRANT SELECT (id, tenant_id, status, next_retry_at, dispatched_at, locked_until),
          UPDATE (dispatched_at) ON webhook_delivery TO docflow_dispatcher;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE ALL ON webhook_delivery FROM docflow_dispatcher;
        DROP POLICY dispatcher ON webhook_delivery;
        ALTER TABLE webhook_delivery DROP COLUMN dispatched_at, DROP COLUMN locked_until;
    """)
