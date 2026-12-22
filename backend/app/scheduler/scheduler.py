import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import bind_context, event, operation_id
from app.db.database import SessionLocal
from app.db.models import Asset, ScanTask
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
                    with bind_context(actor_type="scheduler", correlation_id=operation_id()):
                        await enqueue_scan(db, asset_id, scope="scheduled")
                except ActiveScanError:
                    pass
                asset.last_scheduled_at = slot
        except Exception:
            event(log, logging.ERROR, "SCHEDULER_SCAN_FAILED", "Could not schedule scan",
                  asset_id=asset_id, exc_info=True)


async def scheduled_task_pass():
    from app.api.scan_tasks import select_task_targets, start_run, task_has_active_run
    from fastapi import HTTPException

    async with SessionLocal() as db:
        tasks = (await db.scalars(select(ScanTask))).all()
    for task in tasks:
        schedule = task.configuration.get("schedule")
        slot = scheduled_slot(schedule, datetime.now(timezone.utc)) if schedule else None
        if slot is None or (task.last_scheduled_at and task.last_scheduled_at >= slot):
            continue
        try:
            # Run the nmap -sn discovery sweep before taking the catalogue
            # lock: it can take up to 45s and must not block other
            # catalogue operations while it runs.
            selection = await select_task_targets(task.configuration["targets"])
            async with SessionLocal.begin() as db:
                await lock_catalogue(db)
                current = await db.get(ScanTask, task.id, with_for_update=True)
                if not current or current.configuration.get("schedule") != schedule:
                    continue
                if current.configuration.get("targets") != task.configuration.get("targets"):
                    continue  # targets changed during discovery; picked up on the next pass
                if current.last_scheduled_at and current.last_scheduled_at >= slot:
                    continue
                if not await task_has_active_run(db, current.id):
                    with bind_context(actor_type="scheduler", correlation_id=operation_id()):
                        await start_run(db, current, selection)
                    current.last_scheduled_at = slot
        except HTTPException:
            event(log, logging.WARNING, "SCHEDULER_TASK_SKIPPED", "Scheduled task could not start", task_id=task.id)
        except Exception:
            event(log, logging.ERROR, "SCHEDULER_TASK_FAILED", "Could not schedule task", task_id=task.id, exc_info=True)


async def retain_logs():
    from app.services.log_retention import prune_logs
    async with SessionLocal.begin() as db:
        await prune_logs(db)


def start_scheduler():
    if settings.audit_retention_days or settings.scan_diagnostics_retention_days:
        scheduler.add_job(retain_logs, "interval", minutes=5, id="log-retention",
                          replace_existing=True, coalesce=True, max_instances=1)
    scheduler.add_job(
        scheduled_scan_pass, "interval", seconds=settings.scheduler_interval,
        id="inventory-scheduler", replace_existing=True, coalesce=True, max_instances=1,
    )
    scheduler.add_job(
        scheduled_task_pass, "interval", seconds=settings.scheduler_interval,
        id="task-scheduler", replace_existing=True, coalesce=True, max_instances=1,
    )
    scheduler.start()


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
