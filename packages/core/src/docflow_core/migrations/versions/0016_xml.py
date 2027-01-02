"""e-Fatura XML'i yüklenebilir (TEC-96)."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

CHECK = """
ALTER TABLE document DROP CONSTRAINT document_mime_type_check,
  ADD CONSTRAINT document_mime_type_check CHECK (mime_type IN (%s))%s
"""
OLD = "'application/pdf', 'image/jpeg', 'image/png'"


def upgrade() -> None:
    op.get_bind().exec_driver_sql(CHECK % (f"{OLD}, 'application/xml'", ""))


def downgrade() -> None:
    """Belge silmez: yüklenmiş XML kalır, yenisi kabul edilmez."""
    op.get_bind().exec_driver_sql(CHECK % (OLD, " NOT VALID"))
