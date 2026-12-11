"""Keep unconfirmed bulk targets out of the asset inventory."""
from alembic import op
import sqlalchemy as sa

revision = "0009_pending_discovery"
down_revision = "0008_asset_configuration"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "assets",
        sa.Column("pending_discovery", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Older bulk submissions used the IP as the name and left inventory
    # empty. Retain the target and its runs so another scan can confirm it.
    op.execute("""
        UPDATE assets AS a SET pending_discovery = true
        WHERE a.last_scan_at IS NULL
          AND a.inventory_fingerprint IS NULL
          AND a.hostname = a.ip_address
          AND coalesce(a.fqdn, '') = ''
          AND coalesce(a.description, '') = ''
          AND (a.schedule IS NULL OR json_typeof(a.schedule) = 'null')
          AND EXISTS (SELECT 1 FROM scans AS s WHERE s.asset_id = a.id)
    """)


def downgrade():
    op.drop_column("assets", "pending_discovery")
