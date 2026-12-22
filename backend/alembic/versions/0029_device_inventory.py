"""Store offline device profiles and versioned observations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029_device_inventory"
down_revision = "0028_merge_scripts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assets", sa.Column("device_profile", JSONB()))
    op.create_table(
        "device_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
    )
    op.create_index("ix_device_observation_latest", "device_observations", ["asset_id", "id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM assets WHERE platform='imported')")):
        raise RuntimeError("Archive and remove imported assets before downgrading")
    op.drop_table("device_observations")
    op.drop_column("assets", "device_profile")
