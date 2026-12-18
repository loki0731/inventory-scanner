from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.scan_diagnostics import diagnostic_line, reason_for
from app.core.auth import require_permission
from app.db.database import get_session
from app.db.models import Asset, Scan
from app.schemas import Page, ScanOut
from app.services.scan_queue import cancel_scan


router = APIRouter(
    prefix="/api/v1/scans",
)
INDIVIDUAL_SCOPES = ("individual", "task_single", "scheduled")
ACTIVE_STATUSES = ("QUEUED", "RUNNING")


@router.get("", response_model=Page[ScanOut], dependencies=[Depends(require_permission("scans:read"))])
async def scans(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    asset_id: int | None = None,
    db: AsyncSession = Depends(get_session),
    status_group: Literal["collected", "active", "completed"] | None = None,
    individual: bool = False,
    batch_id: Annotated[int | None, Query(gt=0)] = None,
    sort: Literal["id", "target", "status", "started_at", "finished_at", "duration", "software_count"] | None = None,
    direction: Literal["asc", "desc"] = "asc",
):
    query = select(Scan, Asset.hostname, Asset.ip_address).join(Asset)
    count_query = select(func.count()).select_from(Scan)
    if individual:
        query = query.where(Scan.scope.in_(INDIVIDUAL_SCOPES))
        count_query = count_query.where(Scan.scope.in_(INDIVIDUAL_SCOPES))
    if batch_id is not None:
        batch = await db.get(Scan, batch_id)
        if batch is None or batch.scope != "bulk":
            raise HTTPException(404, "Scan batch not found")
        matching = Scan.correlation_id == batch.correlation_id if batch.correlation_id else Scan.id == batch.id
        query = query.where(Scan.scope == "bulk", matching)
        count_query = count_query.where(Scan.scope == "bulk", matching)

    if status:
        query = query.where(Scan.status == status)
        count_query = count_query.where(Scan.status == status)

    if status_group:
        predicate = {
            "collected": Scan.status.in_(("SUCCESS", "PARTIAL_SUCCESS")),
            "active": Scan.status.in_(ACTIVE_STATUSES),
            "completed": Scan.status.not_in(ACTIVE_STATUSES),
        }[status_group]
        query = query.where(predicate)
        count_query = count_query.where(predicate)

    if asset_id is not None:
        query = query.where(Scan.asset_id == asset_id)
        count_query = count_query.where(Scan.asset_id == asset_id)

    total = await db.scalar(count_query)

    if sort:
        column = {
            "id": Scan.id,
            "target": func.lower(func.coalesce(func.nullif(Asset.hostname, ""), Asset.ip_address)),
            "status": Scan.status,
            "started_at": Scan.started_at,
            "finished_at": Scan.finished_at,
            "duration": Scan.finished_at - Scan.started_at,
            "software_count": Scan.software_count,
        }[sort]
        query = query.order_by((column.desc() if direction == "desc" else column.asc()).nulls_last())
    result = await db.execute(query.order_by(Scan.id.desc()).limit(limit).offset(offset))

    rows = result.all()

    return Page[ScanOut](
        items=[
            ScanOut.model_validate(scan).model_copy(update={
                "target_hostname": hostname, "target_ip": address,
            })
            for scan, hostname, address in rows
        ],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/log.txt", dependencies=[Depends(require_permission("scans:read"))])
async def download_scan_log(db: AsyncSession = Depends(get_session), individual: bool = False):
    engine = db.bind
    newest_id = await db.scalar(select(func.max(Scan.id)))
    scope = [Scan.scope.in_(INDIVIDUAL_SCOPES)] if individual else []

    async def stream():
        yield "Inventory Scanner | Individual scan log\n" + "=" * 60 + "\n"
        before = (newest_id or 0) + 1
        while before > 1:
            async with AsyncSession(bind=engine) as session:
                rows = (await session.execute(
                    select(Scan, Asset.ip_address).join(Asset)
                    .where(Scan.id < before, *scope)
                    .order_by(Scan.id.desc()).limit(250)
                )).all()
            if not rows:
                break
            for scan, ip in rows:
                error = reason_for(scan.status)
                yield (
                    f"\nScan #{scan.id} | {ip} | {scan.status}\n"
                    f"  Started: {scan.started_at or '—'}\n"
                    f"  Finished: {scan.finished_at or '—'}\n"
                    f"  Software: {scan.software_count}\n"
                    + (f"  Reason: {error}\n" if error else "")
                    + "".join(f"  {diagnostic_line(entry)}\n" for entry in scan.stage_events)
                )
            before = rows[-1][0].id

    return StreamingResponse(stream(), media_type="text/plain", headers={
        "Content-Disposition": 'attachment; filename="individual-scans.txt"',
        "Cache-Control": "no-store",
    })


@router.get("/{scan_id}", response_model=ScanOut, dependencies=[Depends(require_permission("scans:read"))])
async def get_scan(
    scan_id: int,
    db: AsyncSession = Depends(get_session),
):
    obj = await db.get(Scan, scan_id)

    if not obj:
        raise HTTPException(
            status_code=404,
            detail="Scan not found",
        )

    return ScanOut.model_validate(obj)


@router.post("/{scan_id}/cancel", response_model=ScanOut, dependencies=[Depends(require_permission("scans:manage"))])
async def cancel(scan_id: int):
    scan, accepted = await cancel_scan(scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found")
    if not accepted:
        raise HTTPException(status_code=409, detail="Scan is already finished")
    return ScanOut.model_validate(scan)
