from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.logging import sanitize
from app.db.database import get_session
from app.db.models import AuditEvent
from app.services.audit import UNKNOWN_ACTOR, metadata
from app.services.audit_query import AuditQuery, audit_columns, audit_conditions, audit_order

router = APIRouter(prefix="/api/v1/audit", dependencies=[Depends(require_permission("audit:read"))])


def document(row):
    return {
        "id": row.id, "occurred_at": row.occurred_at, "timestamp": row.occurred_at,
        "event_code": row.event_code or row.action.replace(".", "_").upper(),
        "actor_type": row.actor_type or UNKNOWN_ACTOR, "actor_id": row.actor_id, "actor_name": sanitize(row.actor_name),
        "action": row.action, "resource_type": row.resource_type, "resource_id": row.resource_id,
        "resource_name": sanitize(row.resource_name), "outcome": row.outcome, "request_id": row.request_id,
        "correlation_id": row.correlation_id, "source_ip": row.source_ip,
        "details": metadata(row.details), "metadata": metadata(row.details),
    }


@router.get("")
async def audit_log(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                    db: AsyncSession = Depends(get_session)):
    """Keep the original response shape for existing audit consumers."""
    rows = (await db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit).offset(offset))).all()
    return [document(row) for row in rows]


class AuditPage(AuditQuery):
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0)


@router.get("/events")
async def events(query: Annotated[AuditPage, Query()], db: AsyncSession = Depends(get_session)):
    limit, offset = query.limit, query.offset
    columns = audit_columns()
    conditions = audit_conditions(columns, query)
    total = await db.scalar(select(func.count()).select_from(AuditEvent).where(*conditions))
    rows = (await db.scalars(select(AuditEvent).where(*conditions).order_by(
        *audit_order(columns, query)
    ).limit(limit).offset(offset))).all()
    return {"items": [document(row) for row in rows], "total": total, "limit": limit, "offset": offset}
