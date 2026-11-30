"""Inventory observation metadata and a commit-ordered change feed."""
import uuid

from alembic import op
import sqlalchemy as sa

revision = "0007_inventory_sync"
down_revision = "0006_scan_queue"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assets", sa.Column("inventory_updated_at", sa.DateTime(timezone=True)))
    op.add_column("software", sa.Column("observation", sa.JSON()))
    op.add_column("software", sa.Column("observation_status", sa.String(24)))
    op.add_column("software", sa.Column("inventory_updated_at", sa.DateTime(timezone=True)))
    op.create_table(
        "inventory_feed_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scanner_instance_id", sa.String(36), nullable=False),
        sa.Column("cursor", sa.BigInteger(), nullable=False),
    )
    op.bulk_insert(
        sa.table("inventory_feed_state", sa.column("id"), sa.column("scanner_instance_id"), sa.column("cursor")),
        [{"id": 1, "scanner_instance_id": str(uuid.uuid4()), "cursor": 0}],
    )
    op.create_table(
        "inventory_feed_events",
        sa.Column("cursor", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("inventory_feed_events")
    op.drop_table("inventory_feed_state")
    for column in ("observation", "observation_status", "inventory_updated_at"):
        op.drop_column("software", column)
    op.drop_column("assets", "inventory_updated_at")
