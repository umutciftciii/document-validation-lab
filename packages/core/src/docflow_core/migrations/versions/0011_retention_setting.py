"""Çalışma alanının saklama süresi uygulamadan değiştirilebilir."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("GRANT UPDATE (retention_default_days) ON tenant TO docflow_app")


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "REVOKE UPDATE (retention_default_days) ON tenant FROM docflow_app"
    )
