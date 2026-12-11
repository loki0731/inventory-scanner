"""Persist scan tasks, immutable run settings and per-target results."""
from alembic import op
import sqlalchemy as sa

revision = "0010_scan_tasks"
down_revision = "0009_pending_discovery"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scan_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "scan_task_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("scan_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_scan_task_runs_task_id", "scan_task_runs", ["task_id"])
    op.create_table(
        "scan_task_targets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("scan_task_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scan_id", sa.Integer(), sa.ForeignKey("scans.id", ondelete="SET NULL"), unique=True),
        sa.Column("ip_address", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("result", sa.JSON()),
    )
    op.create_index("ix_scan_task_targets_run_id", "scan_task_targets", ["run_id"])


def downgrade():
    op.drop_table("scan_task_targets")
    op.drop_table("scan_task_runs")
    op.drop_table("scan_tasks")
