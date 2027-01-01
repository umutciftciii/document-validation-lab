"""Webhook hedefi, olay ve teslimat denemeleri.

Her deneme ayrı satırdır. Hedef veya belge silinince teslimatları da silinir.
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TYPES = (
    "ARRAY['document.needs_review', 'document.approved', 'document.rejected', 'document.failed']"
)


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(f"""
        CREATE TABLE webhook_endpoint (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          url text NOT NULL CHECK (starts_with(url, 'https://') AND length(url) <= 2048),
          secret_ciphertext bytea NOT NULL,
          subscribed_events text[] NOT NULL
            CHECK (cardinality(subscribed_events) > 0 AND subscribed_events <@ {TYPES}),
          enabled boolean NOT NULL DEFAULT true,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, id)
        );
        CREATE TABLE webhook_event (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          document_id uuid NOT NULL,
          job_id uuid NOT NULL,
          type text NOT NULL CHECK (type = ANY ({TYPES})),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, id),
          FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id)
            ON DELETE CASCADE,
          FOREIGN KEY (tenant_id, job_id) REFERENCES processing_job (tenant_id, id)
            ON DELETE CASCADE
        );
        CREATE TABLE webhook_delivery (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id uuid NOT NULL REFERENCES tenant,
          endpoint_id uuid NOT NULL,
          event_id uuid NOT NULL,
          attempt smallint NOT NULL CHECK (attempt BETWEEN 1 AND 5),
          status text NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'delivered', 'failed', 'dead')),
          http_status smallint,
          error text CHECK (error IN ('timeout', 'connection_failed', 'address_not_allowed')),
          next_retry_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, endpoint_id, event_id, attempt),
          CHECK ((status = 'pending') = (next_retry_at IS NOT NULL)),
          FOREIGN KEY (tenant_id, endpoint_id) REFERENCES webhook_endpoint (tenant_id, id)
            ON DELETE CASCADE,
          FOREIGN KEY (tenant_id, event_id) REFERENCES webhook_event (tenant_id, id)
            ON DELETE CASCADE
        );
        CREATE INDEX ON webhook_endpoint (tenant_id, created_at DESC, id DESC);
        CREATE INDEX ON webhook_event (tenant_id, document_id);
        CREATE INDEX ON webhook_delivery (tenant_id, endpoint_id, created_at DESC, id DESC);
        CREATE INDEX ON webhook_delivery (tenant_id, event_id);
        CREATE INDEX webhook_delivery_due ON webhook_delivery (next_retry_at)
          WHERE status = 'pending';
    """)
    for table, grants in {
        # `enabled` yetkisi FOR KEY SHARE için gerekir.
        "webhook_endpoint": "SELECT, INSERT, UPDATE (enabled), DELETE",
        "webhook_event": "SELECT, INSERT, DELETE",
        "webhook_delivery": (
            "SELECT, INSERT, UPDATE (status, http_status, error, next_retry_at), DELETE"
        ),
    }.items():
        connection.exec_driver_sql(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON {table}
              USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());
            GRANT {grants} ON {table} TO docflow_app;
        """)


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP TABLE webhook_delivery; DROP TABLE webhook_event; DROP TABLE webhook_endpoint;"
    )
