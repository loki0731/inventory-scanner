"""Track the one-time setup of a local administrator."""
from alembic import op
import sqlalchemy as sa

revision = "0014_administrator_setup"
down_revision = "0013_rbac"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "administrator_setup",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_administrator_setup_singleton"),
    )
    op.execute("""
        INSERT INTO administrator_setup (id, completed_at)
        SELECT 1, CASE WHEN EXISTS (
            SELECT 1 FROM user_accounts AS account
            JOIN access_roles AS role ON role.id = account.role_id
            WHERE account.enabled AND role.permissions::jsonb @> '["access:manage"]'::jsonb
        ) THEN CURRENT_TIMESTAMP END
    """)


def downgrade():
    op.drop_table("administrator_setup")
