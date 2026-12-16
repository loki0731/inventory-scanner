"""Append-only application audit events written in the caller's transaction."""
from ipaddress import ip_address

from app.core.logging import clean_text, context, sanitize
from app.db.models import AuditEvent

UNKNOWN_ACTOR = "unknown"

# Only safe, purpose-specific fields are allowed at the top level.
METADATA_FIELDS = frozenset({
    "actor", "name", "old_name", "kind", "original", "canonical", "normalized", "status",
    "asset_id", "scan_id", "run_id", "task_id", "credential_id", "credential_ids",
    "software_count", "collectors_ok", "collectors_failed", "reason_code", "format", "data_source",
    "rows", "assets", "count", "profile", "changes", "permission", "route", "http_status",
    "schedule_changed", "role_id", "enabled", "operation", "project_ids",
})
CHANGE_FIELDS = frozenset({
    "enabled", "role_id", "permissions", "name", "projects", "tags", "schedule", "type",
    "platform", "port", "verify_tls", "use_https", "credential_type", "visibility", "format",
    "data_source", "rules", "rule_count", "columns", "max_concurrent",
})


def metadata(details):
    safe = {key: value for key, value in (details or {}).items() if key in METADATA_FIELDS}
    if "changes" in safe:
        changes = safe.pop("changes")
        if isinstance(changes, dict):
            safe["changes"] = {
                key: {side: change[side] for side in ("before", "after") if side in change}
                for key, change in changes.items() if key in CHANGE_FIELDS and isinstance(change, dict)
            }
    return sanitize(safe)


def changed(before, after):
    return {key: {"before": before.get(key), "after": after.get(key)}
            for key in CHANGE_FIELDS if before.get(key) != after.get(key)}


async def audit(db, action, resource_type, resource_id=None, outcome="success", details=None, *,
                actor=None, actor_type=None, actor_id=None, actor_name=None, resource_name=None):
    active = context()
    principal = actor or db.info.get("principal") or active.get("principal")
    actor_id = actor_id if actor_id is not None else getattr(principal, "user_id", None)
    if not actor_type:
        actor_type = "user" if actor_id is not None else "service" if principal else active.get("actor_type", "system")
    name = actor_name or getattr(principal, "username", None)
    if not name and actor_type in {"system", "service", "scheduler"}:
        name = actor_type
    address = active.get("source_ip")
    try:
        address = str(ip_address(address)) if address else None
    except ValueError:
        address = None
    db.add(AuditEvent(
        action=action, event_code=action.replace(".", "_").upper(), resource_type=resource_type,
        resource_id=clean_text(str(resource_id), 128) if resource_id is not None else None,
        resource_name=clean_text(resource_name, 255) if resource_name else None,
        outcome=outcome, details=metadata(details), actor_type=actor_type, actor_id=actor_id,
        actor_name=clean_text(name, 128) if name else None,
        request_id=active.get("request_id"), correlation_id=active.get("correlation_id"), source_ip=address,
    ))
