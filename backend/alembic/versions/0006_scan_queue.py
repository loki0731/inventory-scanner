"""Persist cancellation requests and enforce one active scan per asset."""

from alembic import op
import sqlalchemy as sa

revision = "0006_scan_queue"
down_revision = "0005_schema_v2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scans", sa.Column("cancel_requested_at", sa.DateTime(timezone=True)))
    # Older releases could create duplicates across processes. Keep the oldest
    # active job, preferring a job that had already started.
    op.execute("""
        WITH ranked AS (
            SELECT id, row_number() OVER (
                PARTITION BY asset_id ORDER BY (status = 'RUNNING') DESC, id
            ) AS position
            FROM scans WHERE status IN ('QUEUED', 'RUNNING')
        )
        UPDATE scans SET status = 'FAILED', finished_at = now(),
            error = 'Superseded by another active scan during queue migration'
        FROM ranked WHERE scans.id = ranked.id AND ranked.position > 1
    """)
    op.create_index(
        "uq_scans_active_asset", "scans", ["asset_id"], unique=True,
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
    )
    op.create_index(
        "ix_scans_queue", "scans", ["id"],
        postgresql_where=sa.text("status = 'QUEUED'"),
    )


def downgrade():
    op.drop_index("ix_scans_queue", table_name="scans")
    op.drop_index("uq_scans_active_asset", table_name="scans")
    op.drop_column("scans", "cancel_requested_at")
