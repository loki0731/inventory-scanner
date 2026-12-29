"""Store standalone host-discovery (nmap -sn) runs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0030_discovery_runs"
down_revision = "0029_device_inventory"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(160)),
        sa.Column("targets", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="RUNNING"),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("alive_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("false_positive_guard", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("results", JSONB()),
        sa.Column("error", sa.Text()),
        sa.Column("correlation_id", sa.String(64)),
        sa.Column("created_by", sa.String(255)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_discovery_runs_started_at", "discovery_runs", ["started_at"])


def downgrade():
    op.drop_table("discovery_runs")
