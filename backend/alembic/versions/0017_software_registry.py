"""Index global software installations, history and reusable groups."""
from alembic import op

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, MetaData, String, Table, Text, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.services.software_registry_projection import projected_rows, reconcile, registry_update

revision = "0017_software_registry"
down_revision = "0016_inventory_configuration"
branch_labels = None
depends_on = None

metadata = MetaData()
Table("assets", metadata, Column("id", Integer, primary_key=True))
Table("scans", metadata, Column("id", Integer, primary_key=True))
installations = Table(
    "software_registry_installations", metadata,
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
    Column("key", String(64), primary_key=True),
    Column("base_name", Text, nullable=False),
    Column("base_vendor", Text),
    Column("original_name", Text),
    Column("original_vendor", Text),
    Column("original_version", Text),
    Column("version", Text),
    Column("architecture", Text),
    Column("os", Text),
    Column("path", Text),
    Column("installation_date", Text),
    Column("package_manager", Text),
    Column("sources", JSONB, nullable=False),
    Column("details", JSONB, nullable=False),
    Column("first_seen", DateTime(timezone=True), nullable=False),
    Column("last_seen", DateTime(timezone=True), nullable=False),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    Column("last_successful_inventory", DateTime(timezone=True)),
    Column("status", String(10), nullable=False),
    CheckConstraint("status IN ('PRESENT', 'STALE', 'REMOVED')", name="ck_registry_status"),
)
Index("ix_registry_vendor_name", installations.c.base_vendor, installations.c.base_name)
Index("ix_registry_name_version", installations.c.base_name, installations.c.version)
Index("ix_registry_status_seen", installations.c.status, installations.c.last_seen)
Index("ix_registry_sources", installations.c.sources, postgresql_using="gin")

changes = Table(
    "software_registry_changes", metadata,
    Column("id", Integer, primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("scan_id", ForeignKey("scans.id", ondelete="SET NULL"), index=True),
    Column("detected_at", DateTime(timezone=True), nullable=False, index=True),
    Column("event_type", String(32), nullable=False, index=True),
    Column("base_name", Text, nullable=False),
    Column("base_vendor", Text),
    Column("original_name", Text),
    Column("original_vendor", Text),
    Column("version", Text),
    Column("architecture", Text),
    Column("os", Text),
    Column("package_manager", Text),
    Column("sources", JSONB, nullable=False),
    Column("old_value", JSONB),
    Column("new_value", JSONB),
)

groups = Table(
    "software_registry_groups", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(150), nullable=False, unique=True),
    Column("description", Text, nullable=False),
    Column("color", String(7), nullable=False),
    Column("definition", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

aliases = Table(
    "software_registry_aliases", metadata,
    Column("kind", String(8), primary_key=True),
    Column("original", Text, primary_key=True),
    Column("normalized", Text, nullable=False),
    CheckConstraint("kind IN ('product', 'vendor')", name="ck_registry_alias_kind"),
)


def upgrade():
    from sqlalchemy import insert, select, text

    bind = op.get_bind()
    for table in (installations, changes, groups, aliases):
        table.create(bind)
    # Replay existing snapshots in bounded batches to preserve detection dates
    # and build history using the same completeness rules as new scans.
    cursor = 0
    while True:
        batch = bind.execute(text("""
            SELECT sn.id, sn.asset_id, sn.scan_id, sn.payload,
                   COALESCE(s.finished_at, sn.collected_at) AS observed_at
            FROM inventory_snapshots sn JOIN scans s ON s.id = sn.scan_id
            WHERE sn.id > :cursor ORDER BY sn.id LIMIT 100
        """), {"cursor": cursor}).mappings().all()
        if not batch:
            break
        for snapshot in batch:
            asset_id = snapshot["asset_id"]
            observed_at = snapshot["observed_at"]
            previous = {row["key"]: dict(row) for row in bind.execute(
                select(installations).where(installations.c.asset_id == asset_id)
            ).mappings()}
            if any(row["observed_at"] > observed_at for row in previous.values()):
                continue
            payload = snapshot["payload"]
            updates, events = reconcile(
                previous, projected_rows(asset_id, payload, observed_at), payload.get("coverage") or {},
                observed_at, snapshot["scan_id"],
            )
            if updates:
                bind.execute(registry_update(installations), updates)
            if events:
                bind.execute(insert(changes), events)
        cursor = batch[-1]["id"]


def downgrade():
    for table in (aliases, groups, changes, installations):
        op.drop_table(table.name)
