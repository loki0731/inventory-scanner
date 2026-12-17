from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.db.database import get_session
from app.db.models import Asset, InventorySnapshot, Scan, Software, utcnow
from app.schemas import DashboardOut

router = APIRouter(prefix="/api/v1/dashboard")
FAILURES = {"AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "FAILED", "CANCELLED"}


@router.get("", response_model=DashboardOut, dependencies=[Depends(require_permission("dashboard:read"))])
async def dashboard(db: AsyncSession = Depends(get_session)):
    latest = select(
        InventorySnapshot.payload["complete"].as_boolean().label("complete"),
        InventorySnapshot.asset_id,
    ).distinct(InventorySnapshot.asset_id).order_by(
        InventorySnapshot.asset_id, InventorySnapshot.id.desc(),
    ).subquery()
    query = select(
        Asset.last_scan_at, Asset.last_scan_status, Asset.scan_interval,
        latest.c.complete,
    ).outerjoin(latest, latest.c.asset_id == Asset.id).where(Asset.pending_discovery.is_(False))
    counts = Counter()
    failures = Counter()
    now = utcnow()
    for observed, status, interval, complete in await db.execute(query):
        if status in FAILURES:
            failures[status] += 1
        counts["registered"] += 1
        if observed is None or status in FAILURES or now - observed > timedelta(seconds=interval):
            continue
        if status == "SUCCESS" and complete:
            counts["complete"] += 1
        else:
            counts["partial"] += 1

    software = await db.scalar(select(func.count()).select_from(Software).where(Software.active.is_(True))) or 0
    last = await db.scalar(select(func.max(Scan.finished_at)).where(Scan.status.in_(("SUCCESS", "PARTIAL_SUCCESS"))))
    return DashboardOut(
        total_assets=counts["registered"], healthy_assets=counts["complete"],
        partial_assets=counts["partial"], failed_assets=sum(failures.values()),
        failures_by_status=dict(failures), total_software=software, last_scan_at=last,
    )
