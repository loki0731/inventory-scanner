"""Persist project names independently of asset membership."""
from alembic import op
import sqlalchemy as sa

revision = "0011_projects"
down_revision = "0010_scan_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("projects", sa.Column("name", sa.String(100), primary_key=True))
    op.execute("""
        INSERT INTO projects (name)
        SELECT DISTINCT project.name
        FROM assets CROSS JOIN LATERAL json_array_elements_text(assets.projects) AS project(name)
        WHERE length(project.name) BETWEEN 1 AND 100
    """)


def downgrade():
    op.drop_table("projects")
