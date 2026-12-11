"""Add weekly scan schedules, projects and tags."""
from alembic import op
import sqlalchemy as sa

revision = "0008_asset_configuration"
down_revision = "0007_inventory_sync"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assets", sa.Column("schedule", sa.JSON()))
    op.add_column("assets", sa.Column("last_scheduled_at", sa.DateTime(timezone=True)))
    op.add_column("assets", sa.Column("projects", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("assets", sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"))


def downgrade():
    for column in ("tags", "projects", "last_scheduled_at", "schedule"):
        op.drop_column("assets", column)
