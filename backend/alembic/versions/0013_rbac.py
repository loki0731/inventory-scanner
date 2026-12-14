"""Add local accounts, configurable roles and revocable browser sessions."""
from alembic import op
import sqlalchemy as sa

_ADMIN = [
    "dashboard:read", "assets:read", "assets:manage", "projects:read", "projects:manage",
    "credentials:read", "credentials:manage", "scans:read", "scans:manage",
    "inventory:read", "exports:read", "audit:read", "access:manage",
]
DEFAULT_ROLES = {
    "Administrator": _ADMIN,
    "Operator": [name for name in _ADMIN if name not in {"access:manage", "credentials:manage", "audit:read"}],
    "Viewer": ["dashboard:read", "assets:read", "projects:read", "inventory:read", "scans:read"],
}

revision = "0013_rbac"
down_revision = "0012_credential_project"
branch_labels = None
depends_on = None


def upgrade():
    roles = op.create_table(
        "access_roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("permissions", sa.JSON(), nullable=False),
    )
    op.bulk_insert(roles, [{"name": name, "permissions": permissions} for name, permissions in DEFAULT_ROLES.items()])
    op.create_table(
        "user_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("access_roles.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_accounts_role_id", "user_accounts", ["role_id"])
    op.create_table(
        "account_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_account_sessions_user_id", "account_sessions", ["user_id"])
    op.create_index("ix_account_sessions_expires_at", "account_sessions", ["expires_at"])
    op.create_table(
        "auth_limits",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("bucket", sa.Integer(), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
    )
    op.create_index("ix_auth_limits_bucket", "auth_limits", ["bucket"])


def downgrade():
    for table in ("auth_limits", "account_sessions", "user_accounts", "access_roles"):
        op.drop_table(table)
