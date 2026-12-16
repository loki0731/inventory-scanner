"""Store report templates, export history and expiring artifacts."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018_report_workspace"
down_revision = "0017_software_registry"
branch_labels = None
depends_on = None


def owner():
    return sa.Column("owner_id", sa.Integer, sa.ForeignKey("user_accounts.id", ondelete="CASCADE"))


def timestamp(name, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade():
    op.create_index("ix_inventory_snapshots_asset_latest", "inventory_snapshots", ["asset_id", "id"])
    op.create_table(
        "report_templates", sa.Column("id", sa.Integer, primary_key=True), owner(),
        sa.Column("actor", sa.String(80), nullable=False), sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text, nullable=False), sa.Column("visibility", sa.String(10), nullable=False),
        sa.Column("configuration", JSONB, nullable=False), sa.Column("import_key", sa.String(64)),
        timestamp("created_at", False), timestamp("updated_at", False),
        sa.UniqueConstraint("actor", "import_key", name="uq_report_template_import"),
        sa.CheckConstraint("visibility IN ('personal', 'shared')", name="ck_report_template_visibility"),
    )
    op.create_index("ix_report_templates_actor", "report_templates", ["actor"])
    op.create_index("ix_report_templates_visibility", "report_templates", ["visibility"])
    op.create_table(
        "report_exports", sa.Column("id", sa.Integer, primary_key=True), owner(),
        sa.Column("actor", sa.String(80), nullable=False), sa.Column("initiator", sa.String(80), nullable=False),
        sa.Column("configuration", JSONB, nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("queued", sa.Boolean, nullable=False), sa.Column("rows", sa.BigInteger),
        sa.Column("assets", sa.BigInteger), sa.Column("processed_rows", sa.BigInteger, nullable=False),
        sa.Column("size_bytes", sa.BigInteger), sa.Column("duration_ms", sa.Integer), sa.Column("error", sa.Text),
        timestamp("created_at", False), timestamp("started_at"), timestamp("finished_at"), timestamp("expires_at"),
        sa.CheckConstraint("status IN ('Pending','Processing','Completed','Failed','Cancelled')", name="ck_report_export_status"),
    )
    op.create_index("ix_report_exports_actor", "report_exports", ["actor"])
    op.create_index("ix_report_exports_expires_at", "report_exports", ["expires_at"])
    op.create_index("ix_report_exports_queue", "report_exports", ["status", "id"])
    op.create_table("report_artifacts",
                    sa.Column("export_id", sa.Integer, sa.ForeignKey("report_exports.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("content", sa.LargeBinary, nullable=False))


def downgrade():
    op.drop_index("ix_inventory_snapshots_asset_latest", table_name="inventory_snapshots")
    op.drop_table("report_artifacts")
    op.drop_table("report_exports")
    op.drop_table("report_templates")
