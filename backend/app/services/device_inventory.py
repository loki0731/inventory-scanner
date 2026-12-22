from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Asset, DeviceObservationRow, Scan, utcnow
from app.normalization.device import DeviceObservation, SECTIONS
from app.services.audit import audit


def observations(asset_id):
    return select(DeviceObservationRow).where(
        DeviceObservationRow.asset_id == asset_id
    ).order_by(DeviceObservationRow.id.desc())


async def record_device(db: AsyncSession, asset: Asset, scan: Scan, data: dict):
    """Use the locked inventory target as the only source of asset identity."""
    if scan.asset_id != asset.id or scan.profile != "full_inventory" or scan.status != "SUCCESS":
        return
    document = DeviceObservation.model_validate(data).document()
    document["hostname"] = asset.hostname
    previous = await db.scalar(observations(asset.id).limit(1))
    if previous and previous.document == document:
        return
    asset.device_profile = document["profile"]
    db.add(DeviceObservationRow(asset_id=asset.id, document=document, recorded_at=scan.finished_at or utcnow()))
    await audit(db, "asset.device_recorded", "asset", asset.id, resource_name=asset.hostname,
                details={"scan_id": scan.id})


async def device_inventory(db: AsyncSession, asset_id: int):
    rows = (await db.scalars(observations(asset_id).limit(50))).all()
    if not rows:
        raise HTTPException(404, "Device observation unavailable")
    current = rows[0].document
    return {
        "schema_version": "1.0", "software": [],
        "device": {
            **current,
            "capabilities": {key: title for key, title in SECTIONS.items() if key in current["sections"]},
            "history": [{"at": row.recorded_at, "hostname": row.document["hostname"],
                         **row.document["profile"]} for row in rows],
        },
    }
