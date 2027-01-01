"""İşin izi: hangi istekten geldiği, ne zaman sıraya girdiği ve adım süreleri."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE processing_job
          ADD COLUMN request_id uuid,
          ADD COLUMN queued_at timestamptz,
          ADD COLUMN stage_started_at timestamptz,
          ADD COLUMN stage_ms jsonb NOT NULL DEFAULT '{}';
        -- Sahibi de RLS'e tabidir; geçmiş satırlar için kısa süre kapatılır.
        ALTER TABLE processing_job NO FORCE ROW LEVEL SECURITY;
        UPDATE processing_job SET queued_at = coalesce(started_at, now());
        ALTER TABLE processing_job FORCE ROW LEVEL SECURITY;
        ALTER TABLE processing_job
          ALTER COLUMN queued_at SET DEFAULT now(), ALTER COLUMN queued_at SET NOT NULL;
        GRANT UPDATE (queued_at, stage_started_at, stage_ms) ON processing_job TO docflow_app;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE processing_job DROP COLUMN request_id, DROP COLUMN queued_at,
          DROP COLUMN stage_started_at, DROP COLUMN stage_ms;
    """)
