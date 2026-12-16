"""Add audit actors and durable job correlation without deleting history."""

import sqlalchemy as sa
from alembic import op

revision = "0019_logging_context"
down_revision = "0018_report_workspace"
branch_labels = None
depends_on = None

AUDIT_COLUMNS = (
    ("event_code", 128), ("actor_type", 16), ("actor_name", 128), ("resource_name", 255),
    ("request_id", 32), ("correlation_id", 32), ("source_ip", 64),
)


def upgrade():
    for name, length in AUDIT_COLUMNS:
        op.add_column("audit_events", sa.Column(name, sa.String(length)))
    op.add_column("audit_events", sa.Column("actor_id", sa.Integer()))
    for name in ("event_code", "actor_type", "actor_id", "request_id", "correlation_id"):
        op.create_index(f"ix_audit_events_{name}", "audit_events", [name])
    for table in ("scans", "scan_task_runs", "report_exports"):
        op.add_column(table, sa.Column("correlation_id", sa.String(32)))
    op.add_column("scans", sa.Column("attempt", sa.Integer(), server_default="0", nullable=False))
    op.add_column("scans", sa.Column("stage_events", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))


def downgrade():
    op.drop_column("scans", "stage_events")
    op.drop_column("scans", "attempt")
    for table in ("scans", "scan_task_runs", "report_exports"):
        op.drop_column(table, "correlation_id")
    for name in ("event_code", "actor_type", "actor_id", "request_id", "correlation_id"):
        op.drop_index(f"ix_audit_events_{name}", table_name="audit_events")
    for name, _ in AUDIT_COLUMNS:
        op.drop_column("audit_events", name)
    op.drop_column("audit_events", "actor_id")
