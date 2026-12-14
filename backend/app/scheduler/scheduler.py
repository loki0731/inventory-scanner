import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import Asset
from app.services.catalogue_lock import lock_catalogue
from app.services.scan_queue import ActiveScanError, enqueue_scan

log = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")


def scheduled_slot(schedule: dict, now: datetime) -> datetime | None:
    zone = ZoneInfo(schedule["timezone"])
    local = now.astimezone(zone)
    if local.weekday() != schedule["weekday"]:
        return None
    hour, minute = map(int, schedule["time"].split(":"))
    slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    slot = slot.astimezone(timezone.utc)
    if slot <= now < slot + timedelta(seconds=max(60, settings.scheduler_interval)):
        return slot
    return None


async def scheduled_scan_pass():
    async with SessionLocal() as db:
        ids = (await db.scalars(select(Asset.id).where(Asset.enabled.is_(True)))).all()
    for asset_id in ids:
        try:
            async with SessionLocal.begin() as db:
                await lock_catalogue(db)
                asset = await db.get(Asset, asset_id, with_for_update={"skip_locked": True})
                if not asset or not asset.enabled or not asset.schedule:
                    continue
                slot = scheduled_slot(asset.schedule, datetime.now(timezone.utc))
                if slot is None or (asset.last_scheduled_at and asset.last_scheduled_at >= slot):
                    continue
                try:
                    await enqueue_scan(db, asset_id)
                except ActiveScanError:
                    pass
                asset.last_scheduled_at = slot
        except Exception:
            log.exception("Could not schedule scan for asset %s", asset_id)


def start_scheduler():
    scheduler.add_job(
        scheduled_scan_pass, "interval", seconds=settings.scheduler_interval,
        id="inventory-scheduler", replace_existing=True, coalesce=True, max_instances=1,
    )
    scheduler.start()


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
