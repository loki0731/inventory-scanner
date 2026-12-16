"""Run one export at a time through the application's PostgreSQL worker model."""
import asyncio
from datetime import timedelta
import logging
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from app.core.auth import api_token_enabled
from app.core.logging import bind_context, event, operation_id
from app.services.audit import audit
from app.db.database import SessionLocal, engine
from app.db.models import AccessRole, UserAccount, utcnow
from app.db.report_models import ReportArtifact, ReportExport
from app.services.report_fields import ReportConfig
from app.services.report_output import generate_document

logger = logging.getLogger(__name__)
ARTIFACT_TTL = timedelta(hours=24)
ACTIVE = ("Pending", "Processing")
# Reserved PostgreSQL advisory lock used only by the report worker.
REPORT_WORKER_LOCK = 719454433


def actor_key(principal):
    return f"user:{principal.user_id}" if principal.user_id is not None else "api"


async def report_grant(db, job):
    if job.owner_id is None:
        return api_token_enabled() and job.actor == "api"
    permissions = await db.scalar(select(AccessRole.permissions).join(
        UserAccount, UserAccount.role_id == AccessRole.id
    ).where(UserAccount.id == job.owner_id, UserAccount.enabled.is_(True), UserAccount.approved_at.is_not(None)))
    if not permissions:
        return False
    grants = ["inventory:read", "exports:read"]
    if job.configuration.get("data_source") == "audit_log":
        grants.append("audit:read")
    return all(permission in permissions or permission.replace(":read", ":manage") in permissions for permission in grants)


async def record_export(db, configuration, principal, *, queued):
    job = ReportExport(configuration=configuration.model_dump(mode="json"), actor=actor_key(principal),
                       owner_id=principal.user_id, initiator=principal.username, queued=queued, correlation_id=operation_id(),
                       status="Pending" if queued else "Processing", started_at=None if queued else utcnow())
    db.add(job)
    await db.flush()
    await audit(db, "report.requested", "report_export", job.id, actor=principal, details={
        "format": configuration.format, "data_source": configuration.data_source,
    })
    await db.commit()
    await db.refresh(job)
    return job


def public_job(job):
    return {key: getattr(job, key) for key in (
        "id", "status", "initiator", "rows", "assets", "processed_rows", "size_bytes", "duration_ms",
        "error", "created_at", "started_at", "finished_at", "expires_at",
    )} | {"title": job.configuration["title"], "format": job.configuration["format"],
         "download_available": job.expires_at is not None and job.expires_at > utcnow() and job.status == "Completed"}


async def execute_export(db, job, *, progress_sessions=None):
    with bind_context(correlation_id=job.correlation_id or operation_id(), export_id=job.id):
        return await _execute_export(db, job, progress_sessions=progress_sessions)


async def _execute_export(db, job, *, progress_sessions=None):
    start = monotonic()
    job_id = job.id
    configuration = ReportConfig.model_validate(job.configuration)
    stats = {}
    event(logger, logging.INFO, "REPORT_GENERATION_STARTED", "Report generation started")

    async def progress(metadata, processed):
        stats.update(metadata)
        if progress_sessions is not None:
            async with progress_sessions.begin() as writer:
                result = await writer.execute(update(ReportExport).where(
                    ReportExport.id == job_id, ReportExport.status == "Processing"
                ).values(rows=metadata["rows"], assets=metadata["assets"], processed_rows=processed))
                if not result.rowcount:
                    raise HTTPException(409, "Export was cancelled")

    try:
        content, stats = await generate_document(db, configuration, progress)
    except Exception as error:
        await db.rollback()
        if not isinstance(error, HTTPException):
            event(logger, logging.ERROR, "REPORT_GENERATION_FAILED", "Report generation failed", exc_info=True)
        else:
            event(logger, logging.WARNING, "REPORT_GENERATION_FAILED", "Report could not be generated")
        detail = str(error.detail) if isinstance(error, HTTPException) else "Report generation failed or exceeded its time limit."
        failed = await db.execute(update(ReportExport).where(
            ReportExport.id == job_id, ReportExport.status == "Processing"
        ).values(status="Failed", error=detail, finished_at=utcnow(),
                 rows=stats.get("rows"), assets=stats.get("assets"), duration_ms=round((monotonic() - start) * 1000)))
        if failed.rowcount:
            await audit(db, "report.failed", "report_export", job_id, outcome="failure", details={
                "format": configuration.format, "data_source": configuration.data_source,
                "rows": stats.get("rows"), "assets": stats.get("assets"),
            })
        await db.commit()
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(500, detail) from error
    now = utcnow()
    result = await db.execute(update(ReportExport).where(
        ReportExport.id == job_id, ReportExport.status == "Processing"
    ).values(status="Completed", finished_at=now, rows=stats["rows"], assets=stats["assets"],
             processed_rows=stats["rows"], size_bytes=len(content), duration_ms=round((monotonic() - start) * 1000),
             expires_at=now + ARTIFACT_TTL if progress_sessions is not None else None))
    if not result.rowcount:
        await db.rollback()
        raise HTTPException(409, "Export was cancelled")
    if progress_sessions is not None:
        db.add(ReportArtifact(export_id=job_id, content=content))
    await audit(db, "report.completed", "report_export", job_id, details={
        "format": configuration.format, "data_source": configuration.data_source,
        "rows": stats["rows"], "assets": stats["assets"],
    })
    await db.commit()
    event(logger, logging.INFO, "REPORT_GENERATION_COMPLETED", "Report generation completed",
          duration_ms=round((monotonic() - start) * 1000))
    return content


async def report_worker(stopping):
    while not stopping.is_set():
        try:
            async with engine.connect() as lock:
                acquired = await lock.exec_driver_sql(f"SELECT pg_try_advisory_lock({REPORT_WORKER_LOCK})")
                if acquired.scalar():
                    try:
                        await drain_reports(stopping)
                    finally:
                        await lock.exec_driver_sql(f"SELECT pg_advisory_unlock({REPORT_WORKER_LOCK})")
        except Exception:
            logger.exception("Report worker failed")
        try:
            await asyncio.wait_for(stopping.wait(), timeout=2)
        except TimeoutError:
            pass


async def drain_reports(stopping, sessions=None):
    sessions = sessions or SessionLocal
    async with sessions.begin() as db:
        # A previous holder cannot still be running a queued job once its
        # advisory lock is gone. Direct HTTP exports are never reclaimed here.
        await db.execute(update(ReportExport).where(
            ReportExport.status == "Processing", ReportExport.queued.is_(True)
        ).values(status="Failed", finished_at=utcnow(), error="Export worker stopped. Run the report again."))
    while not stopping.is_set():
        async with sessions() as db:
            await db.execute(delete(ReportArtifact).where(ReportArtifact.export_id.in_(
                select(ReportExport.id).where(ReportExport.expires_at <= utcnow())
            )))
            job = await db.scalar(select(ReportExport).where(ReportExport.status == "Pending")
                                  .order_by(ReportExport.id).limit(1).with_for_update(skip_locked=True))
            if job is None:
                await db.commit()
                return
            if not await report_grant(db, job):
                job.status, job.error, job.finished_at = "Failed", "Report access expired.", utcnow()
                await db.commit()
                continue
            job.status, job.started_at = "Processing", utcnow()
            await db.commit()
            try:
                await execute_export(db, job, progress_sessions=sessions)
            except HTTPException:
                continue
