"""Associate an optional project with a saved credential."""
from alembic import op
import sqlalchemy as sa

revision = "0012_credential_project"
down_revision = "0011_projects"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("credentials", sa.Column("project", sa.String(100), nullable=True))
    op.create_foreign_key(
        "fk_credentials_project", "credentials", "projects", ["project"], ["name"],
        onupdate="CASCADE", ondelete="SET NULL",
    )
    op.create_index("ix_credentials_project", "credentials", ["project"])


def downgrade():
    op.drop_index("ix_credentials_project", table_name="credentials")
    op.drop_constraint("fk_credentials_project", "credentials", type_="foreignkey")
    op.drop_column("credentials", "project")
