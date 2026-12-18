"""One audit selection for the audit page and the report engine."""
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Text, cast, func, or_

from app.db.models import AuditEvent
from app.services.audit import UNKNOWN_ACTOR
from app.services.software_registry_query import text_match

Term = Annotated[str, Field(max_length=255)]


class AuditQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    actor: Term = ""
    actor_type: Literal["", "user", "system", "scheduler", "service", "unknown"] = ""
    action: Term = ""
    event_code: Term = ""
    resource_type: Term = ""
    resource: Term = ""
    outcome: Term = ""
    request_id: Term = ""
    correlation_id: Term = ""
    source_ip: Term = ""
    q: Term = ""
    sort: Literal["occurred_at", "actor_name", "action", "resource_type", "resource", "outcome", "id"] = "occurred_at"
    direction: Literal["asc", "desc"] = "desc"


def audit_columns():
    return AuditEvent.__table__.c


def event_code(c):
    return func.coalesce(c.event_code, func.upper(func.replace(c.action, ".", "_")))


def actor_type(c):
    return func.coalesce(c.actor_type, UNKNOWN_ACTOR)


def audit_conditions(c, query: AuditQuery):
    clauses = []
    if query.since:
        clauses.append(c.occurred_at >= query.since)
    if query.until:
        clauses.append(c.occurred_at <= query.until)
    lookup = {
        "actor_type": actor_type(c), "event_code": event_code(c),
        **{key: c[key] for key in ("action", "resource_type", "outcome", "request_id", "correlation_id", "source_ip")},
    }
    clauses.extend(value == getattr(query, key) for key, value in lookup.items() if getattr(query, key))
    if query.actor:
        clauses.append(or_(text_match(c.actor_name, "contains", query.actor), cast(c.actor_id, Text) == query.actor))
    if query.resource:
        clauses.append(or_(c.resource_id == query.resource, text_match(c.resource_name, "contains", query.resource)))
    if query.q:
        clauses.append(or_(*(text_match(field, "contains", query.q) for field in (
            c.actor_name, c.action, event_code(c), c.resource_type, c.resource_name, c.resource_id, c.outcome,
        ))))
    return clauses


def audit_order(c, query: AuditQuery):
    column = (func.coalesce(func.nullif(c.resource_name, ""), c.resource_id, c.resource_type)
              if query.sort == "resource" else c[query.sort])
    direction = query.direction
    return ((column.asc() if direction == "asc" else column.desc()).nulls_last(),
            c.id.asc() if direction == "asc" else c.id.desc())
