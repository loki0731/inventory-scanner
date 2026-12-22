"""PostgreSQL-backed scan queue and worker lifecycle."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.logging import bind_context, event, operation_id
from app.db.database import SessionLocal, scan_lock_engine
from app.db.models import ACTIVE_SCAN_PREDICATE, Asset, Credential, Scan, ScanTaskRun, ScanTaskTarget
from app.services.catalogue_lock import lock_catalogue
from app.domain.task_credentials import credential_platform, task_credential_ids
from app.services.audit import audit
from app.services.scan_service import ScanResult, collect_scan, save_inventory, save_unavailable_inventory, scan_trace
from app.services.task_results import save_task_target
from app.services.scan_diagnostics import reason_for, safe_stages, stage_event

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


async def enqueue_scan(db: AsyncSession, asset_id: int, *, profile: str = "full_inventory", scope: str = "individual") -> int:
    correlation_id = operation_id()
    scan_id = await db.scalar(
        insert(Scan).values(asset_id=asset_id, status="QUEUED", profile=profile, scope=scope, correlation_id=correlation_id)
        .on_conflict_do_nothing(
            index_elements=[Scan.asset_id], index_where=ACTIVE_SCAN_PREDICATE,
        )
        .returning(Scan.id)
    )
    if scan_id is None:
        raise ActiveScanError(f"Asset {asset_id} already has an active scan")
    with bind_context(correlation_id=correlation_id):
        await audit(db, "scan.created", "scan", scan_id, details={"asset_id": asset_id, "profile": profile})
        event(logger, logging.INFO, "SCAN_QUEUED", "Scan queued", scan_id=scan_id, asset_id=asset_id)
    return scan_id


async def create_scan(asset_id: int) -> int:
    async with SessionLocal.begin() as db:
        await lock_catalogue(db)
        asset = await db.scalar(
            select(Asset.id).where(Asset.id == asset_id, Asset.platform != "imported")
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
                if scan.profile not in {"connection_check", "discovery"}:
                    asset.last_scan_status = scan.status
            await save_task_target(db, scan)
            with bind_context(correlation_id=scan.correlation_id or operation_id()):
                await audit(db, "scan.cancelled", "scan", scan.id)
        return scan, True


async def claim_scan(
    lock_connection: AsyncConnection, *, segment: str | None = None, worker_id: str | None = None,
) -> Scan | None:
    """Claim a job with per-task and per-segment limits."""
    async with SessionLocal.begin() as db:
        # Serialize just the claim transaction so two workers cannot both take
        # the final slot in a task or segment.
        await db.execute(select(func.pg_advisory_xact_lock(_ASSET_LOCK_NAMESPACE, 0)))
        running = aliased(Scan)
        running_asset = aliased(Asset)
        running_target = aliased(ScanTaskTarget)
        segment_count = select(func.count()).select_from(running).join(
            running_asset, running_asset.id == running.asset_id,
        ).where(running.status == "RUNNING", running_asset.segment == Asset.segment).correlate(Asset).scalar_subquery()
        task_count = select(func.count()).select_from(running).join(
            running_target, running_target.scan_id == running.id,
        ).where(running.status == "RUNNING", running_target.run_id == ScanTaskRun.id).correlate(ScanTaskRun).scalar_subquery()
        segment_limit = case(settings.segment_scan_limits, value=Asset.segment, else_=settings.max_concurrent_scans) if settings.segment_scan_limits else settings.max_concurrent_scans
        candidates = select(Scan).join(Asset, Asset.id == Scan.asset_id).outerjoin(
            ScanTaskTarget, ScanTaskTarget.scan_id == Scan.id,
        ).outerjoin(ScanTaskRun, ScanTaskRun.id == ScanTaskTarget.run_id).where(
            Scan.status == "QUEUED",
            segment_count < segment_limit,
            task_count < func.coalesce(ScanTaskRun.configuration["max_concurrent"].as_integer(), settings.max_concurrent_scans),
        )
        if segment is not None:
            candidates = candidates.where(Asset.segment == segment)
        elif settings.remote_worker_tokens:
            candidates = candidates.where(Asset.segment.not_in(settings.remote_worker_tokens))
        scan = await db.scalar(candidates.order_by(Scan.id).limit(1).with_for_update(of=Scan, skip_locked=True))
        if scan is None or not await lock_connection.scalar(_try_asset_lock(scan.asset_id)):
            return None

        scan.status = "RUNNING"
        scan.correlation_id = scan.correlation_id or operation_id()
        scan.attempt += 1
        scan.started_at = _now()
        with bind_context(correlation_id=scan.correlation_id, scan_id=scan.id, asset_id=scan.asset_id,
                          attempt=scan.attempt):
            scan.stage_events = [*scan.stage_events[-300:], stage_event("configuration", "SUCCESS")]
            event(logger, logging.INFO, "SCAN_STARTED", "Worker claimed scan")
        if worker_id:
            scan.worker_id = worker_id
            scan.worker_claim = str(uuid4())
            scan.worker_expires_at = scan.started_at + timedelta(seconds=90)
        asset = await db.get(Asset, scan.asset_id)
        if scan.profile not in {"connection_check", "discovery"}:
            asset.last_scan_attempt_at = scan.started_at
            asset.last_scan_status = scan.status
        await save_task_target(db, scan)
        return scan


def _requeue(scan: Scan, asset: Asset) -> None:
    scan.status = "QUEUED"
    scan.started_at = None
    scan.finished_at = None
    scan.error = None
    if scan.profile not in {"connection_check", "discovery"}:
        asset.last_scan_status = scan.status


async def recover_scans() -> None:
    """Requeue abandoned claims and honor persisted cancellation requests."""
    async with SessionLocal.begin() as db:
        scans = (await db.scalars(
            select(Scan).where(Scan.status == "RUNNING")
            .order_by(Scan.id).with_for_update(skip_locked=True)
        )).all()
        for scan in scans:
            if scan.worker_expires_at and scan.worker_expires_at > _now():
                continue
            if not await db.scalar(_try_asset_lock(scan.asset_id)):
                continue
            asset = await db.get(Asset, scan.asset_id)
            if scan.cancel_requested_at is not None:
                scan.status = "CANCELLED"
                scan.finished_at = _now()
                scan.error = "Cancelled by user"
                if scan.profile not in {"connection_check", "discovery"}:
                    asset.last_scan_status = scan.status
            elif scan.worker_claim:
                scan.status = "FAILED"
                scan.finished_at = _now()
                scan.error = "Segment worker lease expired"
                scan.worker_claim = None
                scan.worker_expires_at = None
                if scan.profile not in {"connection_check", "discovery"}:
                    asset.last_scan_status = scan.status
            else:
                _requeue(scan, asset)
            await save_task_target(db, scan)
            with bind_context(correlation_id=scan.correlation_id):
                await audit(db, "scan.recovered", "scan", scan.id, details={"status": scan.status})


async def _finish_scan(
    lock_connection: AsyncConnection, scan_id: int, result: ScanResult | None,
    *, publish_unavailable: bool = True, worker_claim: str | None = None,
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
        if scan.worker_claim != worker_claim or (scan.worker_expires_at and scan.worker_expires_at <= _now()):
            return
        asset = await db.get(Asset, scan.asset_id)

        if scan.cancel_requested_at is not None:
            result = ScanResult("CANCELLED", "Cancelled by user",
                                stage_events=result.stage_events if result is not None else [])
        if result is None:
            _requeue(scan, asset)
            await save_task_target(db, scan)
            return

        scan.status = result.status
        scan.finished_at = _now()
        scan.error = reason_for(result.status) if result.error or result.status not in _COMPLETED_STATUSES else None
        scan.worker_expires_at = None
        task = (await db.execute(select(ScanTaskRun.task_id, ScanTaskRun.configuration, ScanTaskTarget.ip_address)
                                 .join(ScanTaskTarget).where(ScanTaskTarget.scan_id == scan.id))).one_or_none()
        task_id = task.task_id if task else None
        if (task and task.configuration.get("platform") is None and asset.pending_discovery
                and task.ip_address == asset.ip_address and result.status in _COMPLETED_STATUSES
                and scan.profile != "connection_check"):
            selected_ids = task_credential_ids(task.configuration)
            for attempt in result.credential_attempts:
                credential_id = attempt.get("credential_id")
                if type(credential_id) is int and credential_id in selected_ids and (
                    attempt.get("hostname") or attempt.get("status") in ("SUCCESS", "PARTIAL_SUCCESS")
                ):
                    credential = await db.get(Credential, credential_id, with_for_update={"key_share": True, "read": True})
                    if credential is not None:
                        asset.platform = credential_platform(credential.type)
                        asset.credential_id = credential.id
                        break
        scan.diagnostics = [
            {"credential_id": item["credential_id"], "status": item["status"]}
            for item in result.credential_attempts if isinstance(item, dict)
            and type(item.get("credential_id")) is int
            and isinstance(item.get("status"), str) and item.get("status") in {"SUCCESS", "PARTIAL_SUCCESS", "FAILED", "TIMEOUT", "AUTH_FAILED", "UNREACHABLE"}
        ]
        steps = safe_stages(result.stage_events, scan, task_id)
        scan.collectors_ok = result.collectors_ok
        scan.collectors_failed = result.collectors_failed
        probe = scan.profile in {"connection_check", "discovery"}
        if not probe:
            asset.last_scan_status = result.status
        elif scan.profile == "discovery" and result.status == "SUCCESS" and asset.pending_discovery:
            hostname = next((attempt.get("hostname") for attempt in result.credential_attempts if attempt.get("hostname")), None)
            if hostname:
                asset.hostname = hostname
                asset.pending_discovery = False
        write_started = monotonic()
        if result.payload is not None:
            scan.software_count = len(result.payload["software"])
            if result.status in _COMPLETED_STATUSES:
                await save_inventory(db, scan, asset, result.payload)
        elif publish_unavailable and not probe and not asset.pending_discovery and result.status in {"AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "FAILED"}:
            await save_unavailable_inventory(db, scan, asset)

        with bind_context(correlation_id=scan.correlation_id, scan_id=scan.id, asset_id=scan.asset_id,
                          task_id=task_id, attempt=scan.attempt, protocol="winrm" if asset.platform == "windows" else "ssh"):
            completed = result.status in _COMPLETED_STATUSES
            steps.extend([
                stage_event("persistence", "SUCCESS" if publish_unavailable else "FAILED", started=write_started,
                            reason=None if publish_unavailable else "DATABASE_WRITE_FAILED"),
                stage_event("completion", result.status, duration_ms=round((scan.finished_at - scan.started_at).total_seconds() * 1000)),
            ])
            scan.stage_events = [*scan.stage_events[-300:], *steps][-600:]
            await save_task_target(db, scan, result.payload, result.credential_attempts)
            event(logger, logging.WARNING if result.status == "PARTIAL_SUCCESS" else logging.INFO if completed else logging.ERROR,
                  "SCAN_COMPLETED" if completed else "SCAN_FAILED", "Scan finished", status=result.status,
                  error_code=reason_for(result.status), duration_ms=steps[-1]["duration_ms"])
            if result.status != "CANCELLED":
                await audit(db, "scan.completed" if completed else "scan.failed", "scan", scan.id,
                            outcome="success" if completed else "failure", details={
                                "status": result.status, "software_count": scan.software_count,
                                "collectors_ok": result.collectors_ok, "collectors_failed": result.collectors_failed,
                                "asset_id": scan.asset_id, "task_id": task_id,
                            })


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
    trace = {"stage": "Scan configuration", "started": monotonic()}
    context = scan_trace.set(trace)
    try:
        work = asyncio.create_task(
            collect_scan(scan.id, scan.asset_id, scan.started_at), name=f"scan-{scan.id}",
        )
    finally:
        scan_trace.reset(context)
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
                stage = "connection" if "connection" in trace["stage"].lower() else "software"
                return ScanResult("TIMEOUT", "Scan time budget exceeded", stage_events=[
                    stage_event(stage, "TIMEOUT", started=trace["started"],
                                reason="CONNECTION_TIMEOUT" if stage == "connection" else "COMMAND_TIMEOUT"),
                ])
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
        task_id = await lock_connection.scalar(select(ScanTaskRun.task_id).join(ScanTaskTarget)
                                               .where(ScanTaskTarget.scan_id == scan.id))
        with bind_context(correlation_id=scan.correlation_id, scan_id=scan.id, asset_id=scan.asset_id,
                          attempt=scan.attempt, task_id=task_id):
            result = await _run_claim(scan, lock_connection, stopping)

            try:
                await _finish_scan(lock_connection, scan.id, result)
            except Exception:
                event(logger, logging.ERROR, "DATABASE_OPERATION_FAILED", "Could not persist scan result",
                          error_code="DATABASE_WRITE_FAILED", exc_info=True)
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
