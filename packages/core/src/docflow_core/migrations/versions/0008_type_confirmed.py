"""Kişinin belge türünü doğruladığı deneme: sınıflandırıcıya sorulmaz."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        "ALTER TABLE processing_job ADD COLUMN type_confirmed boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("ALTER TABLE processing_job DROP COLUMN type_confirmed")
