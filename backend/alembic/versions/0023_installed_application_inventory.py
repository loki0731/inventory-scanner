"""Remove retired Windows collectors from the active inventory projection."""
from alembic import op
from sqlalchemy import select, update

from app.db.models import Asset, InventorySnapshot, Scan, Software
from app.db.software_registry import installations
from app.domain.software_policy import WINDOWS_LEGACY_APPLICATION_SOURCES, windows_application_rows
from app.domain.storage import removable_evidence, removable_path
from app.services.software_registry_projection import projected_rows, registry_update

revision = "0023_installed_app_inventory"
down_revision = "0022_recover_task_scopes"
branch_labels = None
depends_on = None


def update_active_inventory(bind):
    assets = Asset.__table__
    software = Software.__table__
    snapshots = InventorySnapshot.__table__
    scans = Scan.__table__
    windows = select(assets.c.id).where(assets.c.platform == "windows")
    bind.execute(update(software).where(
        software.c.asset_id.in_(windows), software.c.active.is_(True),
        software.c.source.in_(WINDOWS_LEGACY_APPLICATION_SOURCES),
    ).values(active=False, observation_status="REMOVED"))

    latest = select(snapshots.c.asset_id, snapshots.c.payload, snapshots.c.collected_at, snapshots.c.scan_id
                    ).where(snapshots.c.asset_id.in_(windows)).distinct(snapshots.c.asset_id).order_by(
                        snapshots.c.asset_id, snapshots.c.id.desc()).subquery()
    # Keep stored snapshots and change history intact. Rebuild only the active
    # installation projection and preserve the original observation timestamps.
    entries = bind.execute(select(
        latest, scans.c.finished_at
    ).join(scans, scans.c.id == latest.c.scan_id)).mappings()

    for snapshot in entries:
        asset_id = snapshot["asset_id"]
        payload = snapshot["payload"]
        observed_at = snapshot["finished_at"] or snapshot["collected_at"]
        devices = (payload.get("storage") or {}).get("devices", [])
        if devices:
            active = bind.execute(select(software).where(
                software.c.asset_id == asset_id, software.c.active.is_(True)
            )).mappings()
            ids = []
            for row in active:
                observations = (row["observation"] or {}).get("observations") or []
                evidence = [entry.get("evidence") for entry in observations] or [row["evidence"]]
                if all(removable_evidence(entry, devices) for entry in evidence):
                    ids.append(row["id"])
            if ids:
                bind.execute(update(software).where(software.c.id.in_(ids)).values(
                    active=False, observation_status="REMOVED"))

        previous = {row["key"]: dict(row) for row in bind.execute(select(installations).where(
            installations.c.asset_id == asset_id
        )).mappings()}
        filtered = {**payload, "software": windows_application_rows(payload.get("software", []), devices)}
        current = projected_rows(asset_id, filtered, observed_at, accept_partial=True)
        for key, row in current.items():
            old = previous.get(key)
            if old:
                row["first_seen"] = min(old["first_seen"], row["first_seen"])
                row["last_seen"] = max(old["last_seen"], row["last_seen"])
                row["observed_at"] = max(old["observed_at"], row["observed_at"])
                row["last_successful_inventory"] = old["last_successful_inventory"]
                if old["status"] == "STALE":
                    row["status"] = "STALE"
        retired = [
            {**old, "status": "REMOVED"}
            for key, old in previous.items()
            if key not in current and old["status"] != "REMOVED" and (
                set(old["sources"]).intersection(WINDOWS_LEGACY_APPLICATION_SOURCES)
                or removable_path(old["path"], devices)
            )
        ]
        rows = [*current.values(), *retired]
        if rows:
            bind.execute(registry_update(), rows)


def upgrade():
    update_active_inventory(op.get_bind())


def downgrade():
    # Historical observations remain available in the original snapshots.
    pass
