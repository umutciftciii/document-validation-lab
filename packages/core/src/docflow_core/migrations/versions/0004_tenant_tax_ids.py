"""Çalışma alanının kendi vergi numaraları.

Uygulama `tenant` tablosunda yalnızca bu sütunu ve yalnızca bağlamdaki satırı değiştirebilir.
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE tenant ADD COLUMN tax_ids text[] NOT NULL DEFAULT '{}'
          CHECK (cardinality(tax_ids) <= 20);
        GRANT UPDATE (tax_ids) ON tenant TO docflow_app;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE UPDATE (tax_ids) ON tenant FROM docflow_app;
        ALTER TABLE tenant DROP COLUMN tax_ids;
    """)
