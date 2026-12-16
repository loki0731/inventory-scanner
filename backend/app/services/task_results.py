from sqlalchemy import select

from app.db.models import Scan, ScanTaskTarget


async def save_task_target(
    db, scan: Scan, payload: dict | None = None, credential_attempts: list[dict] | None = None,
) -> None:
    target = await db.scalar(select(ScanTaskTarget).where(ScanTaskTarget.scan_id == scan.id))
    if target is None:
        return
    target.status = scan.status
    target.error = scan.error
    identity = (payload or {}).get("asset", {})
    coverage = (payload or {}).get("coverage", {})
    target.result = {
        "started_at": scan.started_at.isoformat() if scan.started_at else None,
        "finished_at": scan.finished_at.isoformat() if scan.finished_at else None,
        "hostname": identity.get("hostname") or next((
            attempt.get("hostname") for attempt in credential_attempts or [] if attempt.get("hostname")
        ), None),
        "worker_id": scan.worker_id,
        "fqdn": identity.get("fqdn"),
        "os": identity.get("os", {}).get("name"),
        "software_count": scan.software_count,
        "collectors_ok": scan.collectors_ok,
        "collectors_failed": scan.collectors_failed,
        "credential_attempts": scan.diagnostics or [],
        "stage_events": scan.stage_events or [],
        "correlation_id": scan.correlation_id,
        "attempt": scan.attempt,
        "asset_id": scan.asset_id,
        "coverage": [
            {"source": source, **detail}
            for source, detail in sorted(coverage.items())
        ],
        "collector_errors": [
            {"collector": entry.get("collector"), "error": entry.get("error")}
            for entry in (payload or {}).get("collector_errors", [])
        ],
        "collected": {
            section: len((payload or {}).get(section) or [])
            for section in ("updates", "services", "features", "capabilities", "drivers")
        } if payload is not None else {},
    }
