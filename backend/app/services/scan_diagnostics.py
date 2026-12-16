"""Store bounded stage data, excluding command output and free-form errors."""
from datetime import datetime, timezone
from functools import lru_cache
from time import monotonic

from app.core.logging import context
from app.db.models import utcnow

REASONS = {
    "AUTH_FAILED": "AUTHENTICATION_FAILED", "UNREACHABLE": "HOST_UNREACHABLE",
    "TIMEOUT": "COMMAND_TIMEOUT", "FAILED": "COLLECTION_FAILED",
    "PARTIAL": "PARTIAL_COLLECTION", "PARTIAL_SUCCESS": "PARTIAL_COLLECTION",
    "CANCELLED": "TASK_CANCELLED", "UNSUPPORTED": "UNSUPPORTED_OS",
    "UNAVAILABLE": "COLLECTION_FAILED", "ACCESS_DENIED": "ACCESS_DENIED",
}
STAGES = {
    "configuration": "task_initialization", "port_availability": "port_availability", "connection": "connection", "authentication": "authentication",
    "command": "os_detection", "parse": "data_validation", "completion": "task_completion",
    "persistence": "database_persistence", "normalization": "data_normalization",
    "software": "software_collection", "hardware": "hardware_collection",
    "network": "network_collection", "identity": "users_and_groups_collection", "system": "os_detection",
}
CODES = set(REASONS.values()) | {
    "CONNECTION_REFUSED", "CONNECTION_TIMEOUT", "OS_DETECTION_FAILED", "DATA_PARSE_FAILED",
    "DATABASE_WRITE_FAILED", "INTERNAL_ERROR",
}


def stage_event(stage, status, *, started=None, duration_ms=None, reason=None, collector=None, **ids):
    fields = {**context(), **ids}
    return {
        "timestamp": utcnow().isoformat(),
        **{key: fields.get(key) for key in ("correlation_id", "scan_id", "task_id", "asset_id", "attempt", "protocol")},
        "collector_id": collector, "stage": STAGES.get(stage, stage), "status": status,
        "duration_ms": round((monotonic() - started) * 1000) if started is not None else duration_ms,
        "reason_code": reason if reason in CODES else REASONS.get(status),
    }


def safe_stages(items, scan, task_id=None):
    """Rebuild untrusted worker events from typed fields and controller IDs."""
    result = []
    for item in items[:300]:
        if not isinstance(item, dict):
            continue
        stage = item.get("stage")
        status = item.get("status")
        if not isinstance(stage, str) or stage not in STAGES.values() or not isinstance(status, str) or status not in {
            "SUCCESS", "EMPTY", "PARTIAL", "PARTIAL_SUCCESS", "FAILED", "CANCELLED",
            "UNAVAILABLE", "UNSUPPORTED", "TIMEOUT", "AUTH_FAILED", "UNREACHABLE", "SKIPPED",
        }:
            continue
        duration = item.get("duration_ms")
        collector = item.get("collector_id")
        if not isinstance(collector, str) or collector not in _collectors():
            collector = None
        reason = item.get("reason_code")
        protocol = item.get("protocol")
        clean = stage_event(
            stage, status, duration_ms=duration if type(duration) is int and duration >= 0 else None,
            collector=collector, reason=reason if isinstance(reason, str) else None,
            correlation_id=scan.correlation_id, scan_id=scan.id, asset_id=scan.asset_id,
            attempt=scan.attempt, task_id=task_id, protocol=protocol if protocol in ("ssh", "winrm") else None,
        )
        try:
            timestamp = datetime.fromisoformat(item.get("timestamp"))
            if timestamp.tzinfo:
                clean["timestamp"] = timestamp.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError):
            pass
        result.append(clean)
    return result


@lru_cache(maxsize=1)
def _collectors():
    from app.services.scan_service import _WINDOWS_COLLECTORS
    return {entry[0].name for entry in _WINDOWS_COLLECTORS} | {
        "linux.system", "linux.dpkg", "linux.rpm", "linux.apk", "linux.snap", "linux.flatpak",
    }


def reason_for(status):
    return REASONS.get(status)


def diagnostic_line(entry):
    return " ".join(f"{key}={entry[key]}" for key in (
        "timestamp", "stage", "status", "reason_code", "collector_id", "duration_ms",
        "correlation_id", "task_id", "scan_id", "asset_id", "attempt", "protocol",
    ) if entry.get(key) is not None)
