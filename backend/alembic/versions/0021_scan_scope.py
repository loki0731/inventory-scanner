"""Store task grouping on scans so individual history survives task deletion."""
import sqlalchemy as sa
from alembic import op

revision = "0021_scan_scope"
down_revision = "0020_audit_actors"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scans", sa.Column("scope", sa.String(16), server_default="individual", nullable=False))
    op.add_column("scans", sa.Column("queued_at", sa.DateTime(timezone=True)))
    op.execute("""
        UPDATE scans SET queued_at = COALESCE(started_at, finished_at)
    """)
    op.execute("""
        UPDATE scans AS scan
        SET queued_at = created.occurred_at,
            scope = CASE WHEN created.scheduler THEN 'scheduled' ELSE scan.scope END
        FROM (
            SELECT resource_id, MIN(occurred_at) AS occurred_at, BOOL_OR(actor_type = 'scheduler') AS scheduler
            FROM audit_events WHERE action = 'scan.created' GROUP BY resource_id
        ) AS created
        WHERE created.resource_id = CAST(scan.id AS TEXT)
    """)
    op.execute("""
        UPDATE scans AS scan SET scope = 'bulk'
        FROM audit_events AS event
        WHERE event.action = 'asset.bulk_scan_queued' AND event.correlation_id = scan.correlation_id
    """)
    op.execute("""
        UPDATE scans AS scan SET scope = CASE WHEN run.target_count = 1 THEN 'task_single' ELSE 'task_target' END
        FROM scan_task_targets AS target
        JOIN (SELECT run_id, COUNT(*) AS target_count FROM scan_task_targets GROUP BY run_id) AS run
            ON run.run_id = target.run_id
        WHERE target.scan_id = scan.id
    """)
    op.alter_column("scans", "queued_at", server_default=sa.func.now())
    op.create_index("ix_scans_scope_id", "scans", ["scope", "id"])


def downgrade():
    op.drop_index("ix_scans_scope_id", table_name="scans")
    op.drop_column("scans", "queued_at")
    op.drop_column("scans", "scope")
