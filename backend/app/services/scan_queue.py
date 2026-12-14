"""PostgreSQL-backed scan queue and worker lifecycle."""

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.config import settings
from app.db.database import SessionLocal, scan_lock_engine
from app.db.models import ACTIVE_SCAN_PREDICATE, QUEUED_SCAN_PREDICATE, Asset, Scan, ScanTaskRun, ScanTaskTarget
from app.services.catalogue_lock import lock_catalogue
from app.domain.task_credentials import task_credential_ids
from app.services.audit import audit
from app.services.scan_service import ScanResult, collect_scan, save_inventory, save_unavailable_inventory
from app.services.task_results import save_task_target

logger = logging.getLogger(__name__)

# The two-int advisory lock key reserves a namespace for inventory asset IDs.
_ASSET_LOCK_NAMESPACE = 0x494E5653
_POLL_INTERVAL = 0.25
_RECOVERY_INTERVAL = 5.0
_ACTIVE_STATUSES = {"QUEUED", "RUNNING"}
_COMPLETED_STATUSES = {"SUCCESS", "PARTIAL_SUCCESS"}


class ActiveScanError(RuntimeError):
    pass


class AssetNotFoundError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _try_asset_lock(asset_id: int):
    return select(func.pg_try_advisory_xact_lock(_ASSET_LOCK_NAMESPACE, asset_id))


async def enqueue_scan(db: AsyncSession, asset_id: int) -> int:
    scan_id = await db.scalar(
        insert(Scan).values(asset_id=asset_id, status="QUEUED")
        .on_conflict_do_nothing(
            index_elements=[Scan.asset_id], index_where=ACTIVE_SCAN_PREDICATE,
        )
        .returning(Scan.id)
    )
    if scan_id is None:
        raise ActiveScanError(f"Asset {asset_id} already has an active scan")
    await audit(db, "scan.created", "scan", scan_id)
    return scan_id


async def create_scan(asset_id: int) -> int:
    async with SessionLocal.begin() as db:
        await lock_catalogue(db)
        asset = await db.scalar(
            select(Asset.id).where(Asset.id == asset_id)
            .with_for_update(read=True, key_share=True)
        )
        if asset is None:
            raise AssetNotFoundError(f"Asset {asset_id} not found")
        return await enqueue_scan(db, asset_id)


async def cancel_scan(scan_id: int) -> tuple[Scan | None, bool]:
    async with SessionLocal.begin() as db:
        scan = await db.get(Scan, scan_id, with_for_update=True)
        if scan is None or scan.status not in _ACTIVE_STATUSES:
            return scan, False
        if scan.cancel_requested_at is None:
            scan.cancel_requested_at = _now()
            if scan.status == "QUEUED":
                scan.status = "CANCELLED"
                scan.finished_at = scan.cancel_requested_at
                scan.error = "Cancelled by user"
                asset = await db.get(Asset, scan.asset_id)
                asset.last_scan_status = scan.status
            await save_task_target(db, scan)
            await audit(db, "scan.cancelled", "scan", scan.id)
        return scan, True


async def claim_scan(lock_connection: AsyncConnection) -> Scan | None:
    """Claim one row while retaining its asset lock until transport cleanup."""
    async with SessionLocal.begin() as db:
        scan = await db.scalar(
            select(Scan).where(QUEUED_SCAN_PREDICATE)
            .order_by(Scan.id).limit(1).with_for_update(skip_locked=True)
        )
        if scan is None:
            return None
        if not await lock_connection.scalar(_try_asset_lock(scan.asset_id)):
            return None

        scan.status = "RUNNING"
        scan.started_at = _now()
        asset = await db.get(Asset, scan.asset_id)
        asset.last_scan_attempt_at = scan.started_at
        asset.last_scan_status = scan.status
        await save_task_target(db, scan)
        return scan


def _requeue(scan: Scan, asset: Asset) -> None:
    scan.status = "QUEUED"
    scan.started_at = None
    scan.finished_at = None
    scan.error = None
    asset.last_scan_status = scan.status


async def recover_scans() -> None:
    """Requeue abandoned claims and honor persisted cancellation requests."""
    async with SessionLocal.begin() as db:
        scans = (await db.scalars(
            select(Scan).where(Scan.status == "RUNNING")
            .order_by(Scan.id).with_for_update(skip_locked=True)
        )).all()
        for scan in scans:
            if not await db.scalar(_try_asset_lock(scan.asset_id)):
                continue
            asset = await db.get(Asset, scan.asset_id)
            if scan.cancel_requested_at is not None:
                scan.status = "CANCELLED"
                scan.finished_at = _now()
                scan.error = "Cancelled by user"
                asset.last_scan_status = scan.status
            else:
                _requeue(scan, asset)
            await save_task_target(db, scan)
            await audit(db, "scan.recovered", "scan", scan.id,
                        details={"status": scan.status})


async def _finish_scan(
    lock_connection: AsyncConnection, scan_id: int, result: ScanResult | None,
    *, publish_unavailable: bool = True,
) -> None:
    # Commit the result in the transaction that owns the asset lock. The
    # savepoint allows a failed inventory write to be rolled back and retried
    # as a status-only failure while ownership is still held.
    async with (
        AsyncSession(bind=lock_connection, join_transaction_mode="create_savepoint") as db,
        db.begin(),
    ):
        scan = await db.get(Scan, scan_id, with_for_update=True)
        if scan is None or scan.status != "RUNNING":
            return
        asset = await db.get(Asset, scan.asset_id)

        if scan.cancel_requested_at is not None:
            result = ScanResult("CANCELLED", "Cancelled by user")
        if result is None:
            _requeue(scan, asset)
            await save_task_target(db, scan)
            return

        scan.status = result.status
        scan.finished_at = _now()
        scan.error = result.error
        scan.collectors_ok = result.collectors_ok
        scan.collectors_failed = result.collectors_failed
        asset.last_scan_status = result.status
        if result.payload is not None:
            scan.software_count = len(result.payload["software"])
            if result.status in _COMPLETED_STATUSES:
                await save_inventory(db, scan, asset, result.payload)
        elif publish_unavailable and not asset.pending_discovery and result.status in {"AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "FAILED"}:
            await save_unavailable_inventory(db, scan, asset)

        await save_task_target(db, scan, result.payload, result.credential_attempts)

        # The accepted cancellation was already recorded by the API.
        if result.status != "CANCELLED":
            completed = result.status in _COMPLETED_STATUSES
            await audit(
                db, "scan.completed" if completed else "scan.failed", "scan", scan.id,
                outcome="success" if completed else "failure",
                details={
                    "status": result.status, "software_count": scan.software_count,
                    "collectors_ok": result.collectors_ok,
                    "collectors_failed": result.collectors_failed,
                },
            )


async def _run_claim(
    scan: Scan, lock_connection: AsyncConnection, stopping: asyncio.Event,
) -> ScanResult | None:
    configuration = await lock_connection.scalar(
        select(ScanTaskRun.configuration).join(ScanTaskTarget).where(ScanTaskTarget.scan_id == scan.id)
    )
    count = len(task_credential_ids(configuration or {}))
    # Each credential gets its own scan budget. Allow time for transport cleanup.
    budget = settings.scan_timeout * (count + 1 if count > 1 else 1)
    deadline = asyncio.get_running_loop().time() + budget
    work = asyncio.create_task(
        collect_scan(scan.id, scan.asset_id, scan.started_at), name=f"scan-{scan.id}",
    )
    try:
        while True:
            if stopping.is_set():
                return None
            # Poll on the connection that owns the asset lock, so a lost
            # session also interrupts collection.
            cancellation = await lock_connection.scalar(
                select(Scan.cancel_requested_at.is_not(None)).where(Scan.id == scan.id)
            )
            if cancellation is not False:
                return ScanResult("CANCELLED", "Cancelled by user")
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return ScanResult("TIMEOUT", f"Exceeded scan time budget ({budget}s)")
            done, _ = await asyncio.wait({work}, timeout=min(remaining, _POLL_INTERVAL))
            if done and asyncio.get_running_loop().time() < deadline:
                try:
                    return work.result()
                except Exception:
                    logger.exception("Could not assemble inventory for scan %s", scan.id)
                    return ScanResult("FAILED", "Could not assemble scan inventory")
    finally:
        if not work.done():
            work.cancel()
        # WinRM drains synchronous calls before its coroutine exits. Keep both
        # the RUNNING row and the asset lock until that cleanup has completed.
        drained = asyncio.gather(work, return_exceptions=True)
        try:
            await asyncio.shield(drained)
        except asyncio.CancelledError:
            await drained
            raise


async def process_next_scan(stopping: asyncio.Event) -> bool:
    async with scan_lock_engine.begin() as lock_connection:
        scan = await claim_scan(lock_connection)
        if scan is None:
            return False
        # A synchronous WinRM call can outlast the deadline. Preserve the
        # transaction's advisory lock while the transport drains.
        await lock_connection.exec_driver_sql("SET LOCAL idle_in_transaction_session_timeout = 0")
        result = await _run_claim(scan, lock_connection, stopping)

        try:
            await _finish_scan(lock_connection, scan.id, result)
        except Exception:
            logger.exception("Could not persist result of scan %s", scan.id)
            await _finish_scan(
                lock_connection, scan.id, ScanResult("FAILED", "Could not persist scan result"),
                publish_unavailable=False,
            )
        return True


async def _pause(stopping: asyncio.Event, delay: float) -> None:
    try:
        await asyncio.wait_for(stopping.wait(), delay)
    except TimeoutError:
        pass


async def scan_worker(stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            if await process_next_scan(stopping):
                continue
        except Exception:
            logger.exception("Scan worker failed")
            await _pause(stopping, _RECOVERY_INTERVAL)
            continue
        await _pause(stopping, _POLL_INTERVAL)


async def recover_abandoned_scans(stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            await recover_scans()
        except Exception:
            logger.exception("Scan recovery failed")
        await _pause(stopping, _RECOVERY_INTERVAL)
