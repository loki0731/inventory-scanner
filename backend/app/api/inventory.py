import csv,io
from fastapi import APIRouter,Depends,HTTPException,Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func,select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import require_permission
from app.db.database import get_session
from app.services.software_aggregation import consolidate_software
from app.db.models import Asset,InventoryEvent,InventorySnapshot
router=APIRouter(prefix="/api/v1")
async def _asset(db,asset_id):
    obj=await db.get(Asset,asset_id)
    if not obj: raise HTTPException(404,"Asset not found")
    return obj
async def _latest(db,asset_id): return (await db.execute(select(InventorySnapshot).where(InventorySnapshot.asset_id==asset_id).order_by(InventorySnapshot.id.desc()).limit(1))).scalar_one_or_none()
@router.get("/assets/{asset_id}/inventory", dependencies=[Depends(require_permission("inventory:read"))])
async def inventory(asset_id:int,db:AsyncSession=Depends(get_session)):
    await _asset(db, asset_id)
    row = await _latest(db, asset_id)
    if row is None:
        return {"schema_version": "1.0", "software": []}
    return {**row.payload, "software": consolidate_software(row.payload.get("software", []))}
@router.get("/assets/{asset_id}/inventory/history", dependencies=[Depends(require_permission("inventory:read"))])
async def history(asset_id:int,limit:int=Query(100,ge=1,le=1000),offset:int=Query(0,ge=0),db:AsyncSession=Depends(get_session)):
    await _asset(db,asset_id); q=select(InventoryEvent).where(InventoryEvent.asset_id==asset_id); total=await db.scalar(select(func.count()).select_from(InventoryEvent).where(InventoryEvent.asset_id==asset_id)); rows=(await db.execute(q.order_by(InventoryEvent.occurred_at.desc()).limit(limit).offset(offset))).scalars().all(); return {"items":[{"id":x.id,"scan_id":x.scan_id,"event_type":x.event_type,"name":x.name,"old_version":x.old_version,"new_version":x.new_version,"source":x.source,"occurred_at":x.occurred_at} for x in rows],"total":total or 0,"limit":limit,"offset":offset}
@router.get("/assets/{asset_id}/inventory.json", dependencies=[Depends(require_permission("exports:read"))])
async def inventory_json(asset_id:int,db:AsyncSession=Depends(get_session)): return await inventory(asset_id,db)
@router.get("/exports/assets/{asset_id}.json", dependencies=[Depends(require_permission("exports:read"))])
async def export_json(asset_id:int,db:AsyncSession=Depends(get_session)): return await inventory(asset_id,db)
@router.get("/exports/assets/{asset_id}.csv", dependencies=[Depends(require_permission("exports:read"))])
async def export_csv(asset_id:int,db:AsyncSession=Depends(get_session)):
    payload = await inventory(asset_id, db)
    buf = io.StringIO()
    writer = csv.writer(buf)
    fields = ("name", "version", "vendor", "source", "package_source", "ecosystem",
              "architecture", "first_seen", "last_seen")
    writer.writerow(fields)
    for item in payload["software"]:
        writer.writerow([item.get(field) for field in fields])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={
        "Content-Disposition": f"attachment; filename=asset-{asset_id}-inventory.csv",
    })
