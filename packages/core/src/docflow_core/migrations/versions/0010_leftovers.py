"""Süresi geçen yardımcı kayıtların toplu temizliği.

Temizlikçi çalışma alanlarının yalnızca kimliğini görür ve gönderilmiş outbox kaydını siler.
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql("""
        CREATE POLICY dispatcher ON tenant FOR SELECT TO docflow_dispatcher USING (true);
        GRANT SELECT (id) ON tenant TO docflow_dispatcher;
        GRANT DELETE ON outbox_event TO docflow_dispatcher;
    """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
        REVOKE DELETE ON outbox_event FROM docflow_dispatcher;
        REVOKE SELECT (id) ON tenant FROM docflow_dispatcher;
        DROP POLICY dispatcher ON tenant;
    """)
