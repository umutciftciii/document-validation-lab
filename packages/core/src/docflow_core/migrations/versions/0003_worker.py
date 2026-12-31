"""Worker denemeleri ve kayıp mesajın yeniden gönderimi.

`runs`, bir `attempt` içinde worker'ın işi kaç kez başlattığıdır. Worker'ı öldüren belge sonsuza
dek dönmesin diye kuyrukta değil burada tutulur (ADR-008). Kilidini kaybeden worker'ın yazmasını da
bu değer engeller.
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        ALTER TABLE processing_job ADD COLUMN runs integer NOT NULL DEFAULT 0 CHECK (runs >= 0);
        GRANT UPDATE (runs) ON processing_job TO docflow_app;
        CREATE INDEX processing_job_open ON processing_job (status)
          WHERE status IN ('queued', 'running');
        CREATE INDEX outbox_event_job ON outbox_event ((payload->>'job_id'))
          WHERE topic = 'job.queued';
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        DROP INDEX outbox_event_job;
        DROP INDEX processing_job_open;
        ALTER TABLE processing_job DROP COLUMN runs;
    """)
