"""Webhook imza anahtarı yerinde yenilenir; eskisi kısa süre daha imzalar (TEC-106)."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE webhook_endpoint
          ADD COLUMN previous_secret_ciphertext bytea,
          ADD COLUMN previous_secret_expires_at timestamptz,
          ADD CHECK ((previous_secret_ciphertext IS NULL) = (previous_secret_expires_at IS NULL));
        GRANT UPDATE (secret_ciphertext, previous_secret_ciphertext, previous_secret_expires_at)
          ON webhook_endpoint TO docflow_app;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE UPDATE (secret_ciphertext) ON webhook_endpoint FROM docflow_app;
        ALTER TABLE webhook_endpoint
          DROP COLUMN previous_secret_ciphertext, DROP COLUMN previous_secret_expires_at;
    """)
