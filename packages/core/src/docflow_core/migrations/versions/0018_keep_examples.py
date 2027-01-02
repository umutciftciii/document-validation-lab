"""Örnek yapılan belge saklama süresi dolunca silinmez (TEC-101).

Belge örnekken süresi sonsuzdur; asıl tarihi örnekte durur ve örnek kaldırılınca geri döner.
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def row_security(mode: str) -> None:
    """Sahibi de RLS'e tabidir; var olan örnekler için kısa süre kapatılır."""
    for table in ("schema_example", "document"):
        op.get_bind().exec_driver_sql(f"ALTER TABLE {table} {mode} ROW LEVEL SECURITY")


def upgrade() -> None:
    connection = op.get_bind()
    row_security("NO FORCE")
    connection.exec_driver_sql("""
        ALTER TABLE schema_example ADD COLUMN document_expires_at timestamptz;
        UPDATE schema_example e SET document_expires_at = d.expires_at
          FROM document d WHERE d.id = e.document_id;
        UPDATE document d SET expires_at = 'infinity'
          FROM schema_example e WHERE e.document_id = d.id
          AND d.deleted_at IS NULL AND d.expires_at > now();
        ALTER TABLE schema_example ALTER COLUMN document_expires_at SET NOT NULL;
    """)
    row_security("FORCE")


def downgrade() -> None:
    connection = op.get_bind()
    row_security("NO FORCE")
    connection.exec_driver_sql("""
        UPDATE document d SET expires_at = e.document_expires_at
          FROM schema_example e WHERE e.document_id = d.id;
        ALTER TABLE schema_example DROP COLUMN document_expires_at;
    """)
    row_security("FORCE")
