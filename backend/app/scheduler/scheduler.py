import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import Asset
from app.services.scan_queue import ActiveScanError, AssetNotFoundError, create_scan

log = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")


async def scheduled_scan_pass():
    now = datetime.now(timezone.utc)
    async with SessionLocal() as db:
        assets = (await db.scalars(select(Asset).where(Asset.enabled.is_(True)))).all()
        due = [
            asset.id for asset in assets
            if not asset.last_scan_attempt_at
            or (now - asset.last_scan_attempt_at).total_seconds() >= asset.scan_interval
        ]
    for asset_id in due:
        try:
            await create_scan(asset_id)
        except (ActiveScanError, AssetNotFoundError):
            continue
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
