import csv,io
from fastapi import APIRouter,Depends,HTTPException,Query
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func,select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import require_permission
from app.core.config import settings
from app.services.software_report import (
    MEDIA_TYPES, FleetReportSelection, ReportSelection, SoftwareReport, make_report, render_report,
    report_rows, report_table, search_terms,
)
from app.db.database import get_session
from app.domain.inventory import upgrade_users_section
from app.services.device_inventory import device_inventory
from app.services.inventory_projection import inventory_software
from app.db.models import Asset,InventoryEvent,InventorySnapshot,utcnow
router=APIRouter(prefix="/api/v1")
async def _asset(db,asset_id):
    obj=await db.get(Asset,asset_id)
    if not obj: raise HTTPException(404,"Asset not found")
    return obj
async def _latest(db,asset_id): return (await db.execute(select(InventorySnapshot).where(InventorySnapshot.asset_id==asset_id).order_by(InventorySnapshot.id.desc()).limit(1))).scalar_one_or_none()
@router.get("/assets/{asset_id}/inventory", dependencies=[Depends(require_permission("inventory:read"))])
async def inventory(asset_id:int,db:AsyncSession=Depends(get_session)):
    asset = await _asset(db, asset_id)
    return await _inventory_document(db, asset)


async def _inventory_document(db: AsyncSession, asset: Asset) -> dict:
    row = await _latest(db, asset.id)
    if asset.device_profile:
        equipment = await device_inventory(db, asset.id)
        if row is None:
            return equipment
    if row is None:
        return {"schema_version": "1.0", "software": []}
    document = {**row.payload, "software": inventory_software(asset, row, utcnow())}
    document.pop("device", None)
    if asset.device_profile:
        document["device"] = equipment["device"]
    upgrade_users_section(document)
    return document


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


@router.post("/exports/assets/{asset_id}/software/preview", dependencies=[Depends(require_permission("exports:read"))])
async def preview_software_report(asset_id: int, selection: ReportSelection, db: AsyncSession = Depends(get_session)):
    asset = await _asset(db, asset_id)
    payload = await _inventory_document(db, asset)
    report = make_report(asset.hostname, asset.ip_address, payload["software"], selection)
    return {"columns": report.headers, "rows": report.rows[:5], "total": len(report.rows)}


@router.post("/exports/assets/{asset_id}/software", dependencies=[Depends(require_permission("exports:read"))])
async def export_software_report(asset_id: int, selection: ReportSelection, db: AsyncSession = Depends(get_session)):
    asset = await _asset(db, asset_id)
    payload = await _inventory_document(db, asset)
    report = make_report(asset.hostname, asset.ip_address, payload["software"], selection)
    await db.rollback()
    return await _report_attachment(report, selection, f"asset-{asset_id}-software")


async def _report_attachment(report: SoftwareReport, selection: ReportSelection, filename: str) -> Response:
    content = await run_in_threadpool(render_report, report, selection.format)
    if len(content) > settings.inventory_export_max_bytes:
        raise HTTPException(413, "Report exceeds the export size limit. Select fewer columns or a smaller software group.")
    return Response(content, media_type=MEDIA_TYPES[selection.format], headers={
        "Content-Disposition": f'attachment; filename="{filename}.{selection.format}"',
        "Cache-Control": "no-store",
    })


async def _fleet_report(db: AsyncSession, selection: FleetReportSelection, *, preview: bool = False):
    latest = select(InventorySnapshot.id).where(InventorySnapshot.asset_id == Asset.id).order_by(
        InventorySnapshot.id.desc(),
    ).limit(1).correlate(Asset).scalar_subquery()
    statement = select(Asset, InventorySnapshot).select_from(Asset).join(
        InventorySnapshot, InventorySnapshot.id == latest,
    ).where(
        Asset.pending_discovery.is_(False),
    ).order_by(func.lower(Asset.hostname), Asset.id)
    terms = search_terms(selection.query)
    reference_time = utcnow()
    rows = []
    total = assets = projected_bytes = 0
    stream = await db.stream(statement.execution_options(yield_per=25))
    try:
        async for asset, snapshot in stream:
            context = {"asset_hostname": asset.hostname, "asset_ip": asset.ip_address, "asset_segment": asset.segment}
            previous_total = total
            for row in report_rows(inventory_software(asset, snapshot, reference_time), selection, context, terms):
                total += 1
                if preview and len(rows) >= 5:
                    continue
                if not preview:
                    projected_bytes += sum(len(str(value).encode("utf-8")) + 16 for value in row if value is not None)
                    if projected_bytes > settings.inventory_export_max_bytes:
                        raise HTTPException(413, "Report exceeds the export size limit. Narrow the software search or select fewer columns.")
                rows.append(row)
            if total != previous_total:
                assets += 1
    finally:
        await stream.close()
    return report_table(f"Software across assets · {selection.query}", selection, rows), total, assets


@router.post("/exports/inventory/software/preview", dependencies=[Depends(require_permission("exports:read"))])
async def preview_fleet_software(selection: FleetReportSelection, db: AsyncSession = Depends(get_session)):
    report, total, assets = await _fleet_report(db, selection, preview=True)
    return {"columns": report.headers, "rows": report.rows, "total": total, "assets": assets}


@router.post("/exports/inventory/software", dependencies=[Depends(require_permission("exports:read"))])
async def export_fleet_software(selection: FleetReportSelection, db: AsyncSession = Depends(get_session)):
    report, _, _ = await _fleet_report(db, selection)
    await db.rollback()
    return await _report_attachment(report, selection, "all-assets-software")
