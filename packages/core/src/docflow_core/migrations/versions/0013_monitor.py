"""İzleyicinin okuduğu sütunlar. İçerik, dosya adı ve hedef adresi içinde değildir."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        GRANT SELECT (queued_at, finished_at, error_code, stage_ms)
          ON processing_job TO docflow_dispatcher;
        GRANT SELECT (created_at) ON webhook_delivery TO docflow_dispatcher;
        CREATE INDEX processing_job_finished ON processing_job (finished_at);
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        DROP INDEX processing_job_finished;
        REVOKE SELECT (created_at) ON webhook_delivery FROM docflow_dispatcher;
        REVOKE SELECT (queued_at, finished_at, error_code, stage_ms)
          ON processing_job FROM docflow_dispatcher;
    """)
