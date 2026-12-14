"""Record explicit account approval while preserving existing active users."""
from alembic import op
import sqlalchemy as sa

revision = "0015_account_approval"
down_revision = "0014_administrator_setup"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_accounts", sa.Column("approved_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE user_accounts SET approved_at = CURRENT_TIMESTAMP WHERE enabled AND role_id IS NOT NULL")


def downgrade():
    op.drop_column("user_accounts", "approved_at")
