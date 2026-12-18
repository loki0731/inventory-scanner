"""Store asset script definitions and imported execution results."""
from alembic import op
import sqlalchemy as sa

revision = "0027_asset_script_results"
down_revision = "0026_database_product_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "asset_scripts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("script_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_asset_scripts_asset_id", "asset_scripts", ["asset_id"])
    op.create_table(
        "asset_script_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("script_id", sa.Integer(), sa.ForeignKey("asset_scripts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(160), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), nullable=False),
        sa.Column("stderr", sa.Text(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_asset_script_results_script_id", "asset_script_results", ["script_id"])


def downgrade():
    op.drop_table("asset_script_results")
    op.drop_table("asset_scripts")
