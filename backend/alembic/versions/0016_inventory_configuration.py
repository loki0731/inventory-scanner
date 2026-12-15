"""Store segment membership and portable software collection settings."""
import sqlalchemy as sa
from alembic import op

revision = "0016_inventory_configuration"
down_revision = "0015_account_approval"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assets", sa.Column("segment", sa.String(100), server_default="default", nullable=False))
    op.add_column("assets", sa.Column("source_identifiers", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))
    op.add_column("assets", sa.Column("address_history", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.add_column("assets", sa.Column("portable_paths", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.add_column("scans", sa.Column("diagnostics", sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.add_column("scans", sa.Column("worker_id", sa.String(100)))
    op.add_column("scans", sa.Column("worker_claim", sa.String(36)))
    op.add_column("scans", sa.Column("worker_expires_at", sa.DateTime(timezone=True)))
    op.add_column("scans", sa.Column("profile", sa.String(32), server_default="full_inventory", nullable=False))
    op.add_column("scan_tasks", sa.Column("last_scheduled_at", sa.DateTime(timezone=True)))
    op.create_table(
        "snapshot_deliveries",
        sa.Column("snapshot_id", sa.Integer(), sa.ForeignKey("inventory_snapshots.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(160)),
    )
    op.create_table(
        "integration_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("origin", sa.String(255), nullable=False),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_table(
        "asset_identity_reviews",
        sa.Column("first_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("second_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_assets_segment_address", "assets", ["segment", "ip_address"])


def downgrade():
    op.drop_table("asset_identity_reviews")
    op.drop_table("integration_runs")
    op.drop_table("snapshot_deliveries")
    op.drop_column("assets", "source_identifiers")
    op.drop_index("ix_assets_segment_address", table_name="assets")
    op.drop_column("scan_tasks", "last_scheduled_at")
    op.drop_column("scans", "profile")
    op.drop_column("scans", "worker_id")
    op.drop_column("scans", "worker_claim")
    op.drop_column("scans", "worker_expires_at")
    op.drop_column("scans", "diagnostics")
    op.drop_column("assets", "portable_paths")
    op.drop_column("assets", "address_history")
    op.drop_column("assets", "segment")
