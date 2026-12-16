"""Opt-in retention for audit events and scan diagnostic detail."""
from datetime import timedelta

from sqlalchemy import JSON, Text, cast, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB

from app.core.config import settings
from app.db.models import AuditEvent, Scan, ScanTaskTarget, utcnow

BATCH = 1000


async def prune_logs(db, now=None):
    now = now or utcnow()
    if settings.audit_retention_days:
        cutoff = now - timedelta(days=settings.audit_retention_days)
        expired = select(AuditEvent.id).where(AuditEvent.occurred_at < cutoff).order_by(AuditEvent.id).limit(BATCH)
        await db.execute(delete(AuditEvent).where(AuditEvent.id.in_(expired)))
    if settings.scan_diagnostics_retention_days:
        cutoff = now - timedelta(days=settings.scan_diagnostics_retention_days)
        need_prune = select(Scan.id).where(Scan.finished_at < cutoff).where(
            (func.jsonb_array_length(cast(Scan.stage_events, JSONB)) > 0)
            | (func.jsonb_array_length(cast(Scan.diagnostics, JSONB)) > 0)
        ).order_by(Scan.id).limit(BATCH)
        ids = (await db.scalars(need_prune)).all()
        if ids:
            await db.execute(update(ScanTaskTarget).where(ScanTaskTarget.scan_id.in_(ids)).values(
                result=cast(cast(ScanTaskTarget.result, JSONB).op("-")(literal("stage_events", Text)).op("-")(literal("credential_attempts", Text)), JSON),
            ))
            await db.execute(update(Scan).where(Scan.id.in_(ids)).values(stage_events=[], diagnostics=[]))
