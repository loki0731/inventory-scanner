import asyncio
from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, IPvAnyAddress, StringConstraints
from sqlalchemy import String, case, cast, func, literal, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.assets import queue_bulk_targets, validate_credentials
from app.services.target_discovery import TargetDiscoveryError, TargetSelection, discover_targets, parse_targets
from app.core.auth import Principal, require_permission
from app.db.database import get_session
from app.db.models import Asset, Credential, Scan, ScanTask, ScanTaskRun, ScanTaskTarget, utcnow
from app.schemas import AssetOut, BulkScanCreate, Label, Platform, WeeklySchedule
from app.domain.task_credentials import credential_platform, task_credential_ids
from app.services.audit import audit, changed
from app.core.logging import bind_context, clean_text, operation_id
from app.services.scan_diagnostics import diagnostic_line, reason_for
from app.services.catalogue_lock import lock_catalogue
from app.services.connection_check import check_connection

router = APIRouter(prefix="/api/v1/scan-tasks")

ACTIVE = ("QUEUED", "RUNNING")
COLLECTED = ("SUCCESS", "PARTIAL_SUCCESS")


def has_collected_targets():
    return select(ScanTaskTarget.id).where(
        ScanTaskTarget.run_id == ScanTaskRun.id, ScanTaskTarget.status.in_(COLLECTED)
    ).exists()


effective_status = case(
    (ScanTaskTarget.scan_id.is_(None) & ScanTaskTarget.status.in_(ACTIVE), "FAILED"),
    else_=ScanTaskTarget.status,
)


class TaskConfiguration(BulkScanCreate):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    platform: Platform | None = None
    credential_id: int | None = Field(default=None, gt=0)
    credential_ids: list[Annotated[int, Field(gt=0)]] | None = None
    # vulnerability_scan — заглушка (см. app/services/cve_monitor_export.py):
    # сбор идентичен full_inventory, маркировка профиля зафиксирует точку
    # для будущей выборочной/кастомной отправки в CVE Monitor.
    profile: Literal[
        "full_inventory", "software_inventory", "connection_check", "discovery", "vulnerability_scan",
    ] = "full_inventory"
    schedule: WeeklySchedule | None = None
    max_concurrent: int = Field(default=5, ge=1, le=50)
    projects: list[Label] = Field(default_factory=list, max_length=1)

    def settings(self) -> dict:
        configuration = self.model_dump(mode="json", exclude={"name"})
        ids = task_credential_ids(configuration)
        return {**configuration, "credential_ids": ids, "credential_id": ids[0] if ids else None}



def task_document(task: ScanTask) -> dict:
    return {"id": task.id, "name": task.name, **task.configuration, "credential_ids": task_credential_ids(task.configuration), "created_at": task.created_at}


def run_document(run: ScanTaskRun, counts: dict[str, int]) -> dict:
    return {"id": run.id, "task_id": run.task_id, "name": run.name, **run.configuration,
            "credential_ids": task_credential_ids(run.configuration), "created_at": run.created_at,
            "correlation_id": run.correlation_id, "counts": counts}


def validated_targets(text: str) -> list[str]:
    try:
        return parse_targets(text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def select_task_targets(text: str) -> TargetSelection:
    # Explicit IPs are always queued; CIDR ranges are first narrowed down to
    # responsive hosts with an unauthenticated `nmap -sn` sweep, so a task
    # against a big subnet doesn't waste credentialed attempts on dead hosts.
    try:
        return await discover_targets(text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except TargetDiscoveryError as exc:
        raise HTTPException(502, str(exc)) from exc


async def task_or_404(db: AsyncSession, task_id: int, *, lock: bool = False) -> ScanTask:
    task = await db.get(ScanTask, task_id, with_for_update=lock)
    if task is None:
        raise HTTPException(404, "Scan task not found")
    return task


async def summarize_runs(db: AsyncSession, runs: list[ScanTaskRun]) -> list[dict]:
    counts: dict[int, dict[str, int]] = {run.id: {} for run in runs}
    if counts:
        rows = await db.execute(
            select(ScanTaskTarget.run_id, effective_status, func.count()).where(
                ScanTaskTarget.run_id.in_(counts)
            ).group_by(ScanTaskTarget.run_id, effective_status)
        )
        for run_id, status, count in rows:
            counts[run_id][status] = count
    return [run_document(run, counts[run.id]) for run in runs]


async def task_has_active_run(db: AsyncSession, task_id: int) -> bool:
    active = await db.scalar(
        select(ScanTaskTarget.id).join(ScanTaskRun).where(
            ScanTaskRun.task_id == task_id, effective_status.in_(ACTIVE)
        ).limit(1)
    )
    return active is not None


async def start_run(db: AsyncSession, task: ScanTask, selection: TargetSelection) -> dict:
    ids = task_credential_ids(task.configuration)
    if not ids:
        raise HTTPException(400, "Choose a replacement credential in task settings before running again")
    if await task_has_active_run(db, task.id):
        raise HTTPException(409, "This task already has an active run")

    platform = task.configuration.get("platform")
    credential_platforms = await validate_credentials(db, ids, platform)
    allowed_platforms = set(credential_platforms.values()) if platform is None else None
    config = BulkScanCreate.model_validate({
        **task.configuration, "platform": platform or credential_platforms[ids[0]], "credential_id": ids[0],
    })
    correlation_id = operation_id()
    with bind_context(correlation_id=correlation_id, task_id=task.id):
        result = await queue_bulk_targets(db, config, selection.reachable, task_credential=True,
                                          scope="task_single" if len(selection.targets) == 1 else "task_target",
                                          profile=task.configuration.get("profile", "full_inventory"),
                                          allowed_platforms=allowed_platforms)
    run = ScanTaskRun(task_id=task.id, name=task.name, configuration=task.configuration, correlation_id=correlation_id)
    db.add(run)
    await db.flush()
    queued = {item["ip_address"]: item["scan_id"] for item in result["queued"]}
    skipped = {item["ip_address"]: item["reason"] for item in result["skipped"] + selection.skipped}
    db.add_all([
        ScanTaskTarget(run_id=run.id, ip_address=ip, scan_id=queued.get(ip),
                       status="QUEUED" if ip in queued else "SKIPPED", error=skipped.get(ip))
        for ip in selection.targets
    ])
    counts = {status: count for status, count in (("QUEUED", len(queued)), ("SKIPPED", len(skipped))) if count}
    with bind_context(correlation_id=correlation_id):
        await audit(db, "scan_task.started", "scan_task", task.id, resource_name=task.name,
                    details={"run_id": run.id, "credential_ids": ids, "count": len(queued)})
    return run_document(run, counts)


@router.get("", dependencies=[Depends(require_permission("scans:read"))])
async def list_tasks(db: Annotated[AsyncSession, Depends(get_session)],
                     limit: Annotated[int, Query(ge=1, le=100)] = 25,
                     offset: Annotated[int, Query(ge=0)] = 0):
    tasks = (await db.scalars(select(ScanTask).order_by(ScanTask.id.desc()).offset(offset).limit(limit))).all()
    return {"items": await task_documents(db, tasks), "total": await db.scalar(select(func.count()).select_from(ScanTask))}


async def task_documents(db: AsyncSession, tasks):
    task_ids = [task.id for task in tasks]
    latest = select(ScanTaskRun.task_id, func.max(ScanTaskRun.id)).where(
        ScanTaskRun.task_id.in_(task_ids)
    ).group_by(ScanTaskRun.task_id)
    latest_ids = dict((await db.execute(latest)).tuples().all())
    collected_ids = dict((await db.execute(latest.where(has_collected_targets()))).tuples().all())
    run_ids = set(latest_ids.values()) | set(collected_ids.values())
    runs = (await db.scalars(select(ScanTaskRun).where(ScanTaskRun.id.in_(run_ids)))).all()
    by_id = {run["id"]: run for run in await summarize_runs(db, runs)}
    return [{
        **task_document(task),
        "latest_run": by_id.get(latest_ids.get(task.id)),
        "latest_collected_run": by_id.get(collected_ids.get(task.id)),
    } for task in tasks]



@router.get("/workspace")
async def task_workspace(
    db: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_permission("scans:read"))],
    scheduled: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort: Literal["name", "type", "latest_at", "results"] | None = None,
    direction: Literal["asc", "desc"] = "asc",
    include_individual: bool = True,
):
    task_time = select(func.max(ScanTaskRun.created_at)).where(ScanTaskRun.task_id == ScanTask.id).scalar_subquery()
    task_schedule = func.json_typeof(ScanTask.configuration["schedule"]) == "object"
    latest_run = select(ScanTaskRun.id).where(ScanTaskRun.task_id == ScanTask.id).order_by(
        ScanTaskRun.id.desc()).limit(1).correlate(ScanTask).scalar_subquery()
    target_count = select(func.count()).where(ScanTaskTarget.run_id == latest_run).scalar_subquery()
    task_order = {
        "name": func.lower(ScanTask.name),
        "type": case((task_schedule, "Scheduled"), (target_count > 1, "Multi-host"),
                     (latest_run.is_(None), "Scan task"), else_="Individual"),
        "latest_at": select(ScanTaskRun.created_at).where(ScanTaskRun.id == latest_run).scalar_subquery(),
        "results": target_count,
    }
    task_rows = select(literal("task").label("kind"), ScanTask.id.label("id"),
                       func.coalesce(task_time, ScanTask.created_at).label("latest_at"))
    if sort:
        task_rows = task_rows.add_columns(task_order[sort].label("sort_value"))
    if scheduled:
        task_rows = task_rows.where(task_schedule)
    sources = [task_rows]

    asset_schedule = func.json_typeof(Asset.schedule) == "object"
    include_asset_schedules = principal.allows("assets:read")
    if include_asset_schedules:
        schedule_rows = select(literal("schedule"), Asset.id, Asset.last_scheduled_at).where(asset_schedule)
        if sort:
            has_results = select(Scan.id).where(Scan.asset_id == Asset.id, Scan.scope == "scheduled").exists()
            schedule_order = {"name": func.lower(Asset.hostname), "type": literal("Scheduled"),
                              "latest_at": Asset.last_scheduled_at, "results": case((has_results, 1), else_=0)}
            schedule_rows = schedule_rows.add_columns(schedule_order[sort])
        sources.append(schedule_rows)
    scan_time = func.coalesce(Scan.queued_at, Scan.started_at, Scan.finished_at)
    if not scheduled and include_individual:
        scopes = Scan.scope.in_(("individual", "scheduled"))
        if include_asset_schedules:
            scopes = scopes & ((Scan.scope != "scheduled") | asset_schedule.is_not(True))
        scan_rows = select(literal("scan"), Scan.id, scan_time).join(Asset).where(scopes)
        if sort:
            scan_order = {"name": func.lower(Asset.hostname), "latest_at": scan_time, "results": literal(1),
                          "type": case((Scan.scope == "scheduled", "Scheduled"), else_="Individual")}
            scan_rows = scan_rows.add_columns(scan_order[sort])
        sources.append(scan_rows)
    if not scheduled:
        bulk_rows = select(literal("bulk"), func.min(Scan.id), func.max(scan_time)).where(Scan.scope == "bulk").group_by(
            func.coalesce(Scan.correlation_id, cast(Scan.id, String)))
        if sort:
            bulk_order = {"name": func.concat("multi-host scan #", func.min(Scan.id)), "type": literal("Multi-host"),
                          "latest_at": func.max(scan_time), "results": func.count()}
            bulk_rows = bulk_rows.add_columns(bulk_order[sort])
        sources.append(bulk_rows)

    items = union_all(*sources).subquery()
    total = await db.scalar(select(func.count()).select_from(items))
    query = select(items)
    if sort:
        column = items.c.sort_value
        query = query.order_by((column.desc() if direction == "desc" else column.asc()).nulls_last())
    page = (await db.execute(query.order_by(items.c.latest_at.desc().nulls_last(), items.c.id.desc(), items.c.kind)
                             .offset(offset).limit(limit))).all()
    ids = {kind: [row.id for row in page if row.kind == kind] for kind in ("task", "schedule", "scan", "bulk")}

    tasks = (await db.scalars(select(ScanTask).where(ScanTask.id.in_(ids["task"])))).all() if ids["task"] else []
    documents = {task["id"]: task for task in await task_documents(db, tasks)} if tasks else {}

    assets = {}
    if ids["schedule"]:
        latest_scheduled = select(func.max(Scan.id)).where(Scan.asset_id == Asset.id, Scan.scope == "scheduled").correlate(Asset)
        rows = await db.execute(select(Asset, Scan.status).outerjoin(Scan, Scan.id == latest_scheduled.scalar_subquery())
                                .where(Asset.id.in_(ids["schedule"])))
        assets = {asset.id: (AssetOut.model_validate(asset), status) for asset, status in rows}

    scans = {}
    if ids["scan"]:
        rows = await db.execute(select(Scan, Asset.hostname).join(Asset).where(Scan.id.in_(ids["scan"])))
        scans = {scan.id: (scan, hostname) for scan, hostname in rows}

    bulk_counts: dict[int, dict[str, int]] = {}
    if ids["bulk"]:
        batch = aliased(Scan)
        rows = await db.execute(select(batch.id, Scan.status, func.count()).select_from(batch).join(
            Scan, (Scan.correlation_id == batch.correlation_id) | (Scan.id == batch.id)
        ).where(batch.id.in_(ids["bulk"]), Scan.scope == "bulk").group_by(batch.id, Scan.status))
        for batch_id, status, count in rows:
            bulk_counts.setdefault(batch_id, {})[status] = count

    result = []
    for row in page:
        entry = {"id": row.id, "kind": row.kind, "latest_at": row.latest_at}
        if row.kind == "task" and (task := documents.get(row.id)):
            result.append({**entry, "name": task["name"], "counts": (task.get("latest_run") or {}).get("counts", {}), "task": task})
        elif row.kind == "schedule" and row.id in assets:
            asset, status = assets[row.id]
            result.append({**entry, "name": asset.hostname, "counts": {status: 1} if status else {}, "asset": asset})
        elif row.kind == "scan" and row.id in scans:
            scan, hostname = scans[row.id]
            result.append({**entry, "name": hostname, "counts": {scan.status: 1}, "scheduled": scan.scope == "scheduled"})
        elif row.kind == "bulk":
            result.append({**entry, "name": f"Multi-host scan #{row.id}", "counts": bulk_counts.get(row.id, {})})
    return {"items": result, "total": total}


@router.post("", status_code=201, dependencies=[Depends(require_permission("scans:manage"))])
async def create_task(data: TaskConfiguration, db: Annotated[AsyncSession, Depends(get_session)]):
    configuration = data.settings()
    ids = task_credential_ids(configuration)
    if not ids:
        raise HTTPException(400, "Choose a credential before running the task")
    await validate_credentials(db, ids, data.platform)
    await db.rollback()
    selection = await select_task_targets(data.targets)
    await lock_catalogue(db)
    task = ScanTask(name=data.name, configuration=configuration)
    db.add(task)
    await db.flush()
    await audit(db, "scan_task.created", "scan_task", task.id, resource_name=task.name)
    run = await start_run(db, task, selection)
    document = {**task_document(task), "latest_run": run}
    await db.commit()
    return document


@router.put("/{task_id}", dependencies=[Depends(require_permission("scans:manage"))])
async def edit_task(task_id: int, data: TaskConfiguration, db: Annotated[AsyncSession, Depends(get_session)]):
    validated_targets(data.targets)
    await lock_catalogue(db)
    task = await task_or_404(db, task_id, lock=True)
    configuration = data.settings()
    await validate_credentials(db, configuration["credential_ids"], data.platform)
    task.name = data.name
    before = task.configuration
    task.configuration = configuration
    await audit(db, "scan_task.updated", "scan_task", task.id, resource_name=task.name,
                details={"changes": changed(before, configuration), "schedule_changed": before.get("schedule") != configuration.get("schedule")})
    document = task_document(task)
    await db.commit()
    return document


@router.delete("/{task_id}", status_code=204, dependencies=[Depends(require_permission("scans:manage"))])
async def delete_task(task_id: int, db: Annotated[AsyncSession, Depends(get_session)]) -> None:
    await lock_catalogue(db)
    task = await task_or_404(db, task_id, lock=True)
    scan_ids = select(ScanTaskTarget.scan_id).join(ScanTaskRun).where(ScanTaskRun.task_id == task_id)
    now = utcnow()
    await db.execute(update(Scan).where(Scan.id.in_(scan_ids), Scan.status == "QUEUED").values(
        status="CANCELLED", finished_at=now, cancel_requested_at=now, error="Scan task deleted",
    ))
    await db.execute(update(Scan).where(Scan.id.in_(scan_ids), Scan.status == "RUNNING",
                                        Scan.cancel_requested_at.is_(None)).values(cancel_requested_at=now))
    await db.delete(task)
    await audit(db, "scan_task.deleted", "scan_task", task_id)
    await db.commit()


@router.post("/{task_id}/runs", status_code=202, dependencies=[Depends(require_permission("scans:manage"))])
async def rerun_task(task_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    task = await task_or_404(db, task_id)
    configuration = task.configuration
    if not task_credential_ids(configuration):
        raise HTTPException(400, "Choose a replacement credential in task settings before running again")
    if await task_has_active_run(db, task.id):
        raise HTTPException(409, "This task already has an active run")
    await db.rollback()
    selection = await select_task_targets(configuration["targets"])

    await lock_catalogue(db)
    task = await task_or_404(db, task_id, lock=True)
    if task.configuration != configuration:
        raise HTTPException(409, "Task settings changed during discovery. Run the task again.")
    run = await start_run(db, task, selection)
    await audit(db, "scan_task.restarted", "scan_task", task.id, details={"run_id": run["id"]})
    await db.commit()
    return run


@router.post("/{task_id}/runs/{run_id}/cancel", status_code=204,
             dependencies=[Depends(require_permission("scans:manage"))])
async def cancel_run(task_id: int, run_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    run = await db.scalar(select(ScanTaskRun).where(ScanTaskRun.id == run_id, ScanTaskRun.task_id == task_id))
    if run is None:
        raise HTTPException(404, "Task run not found")
    targets = select(ScanTaskTarget.scan_id).where(ScanTaskTarget.run_id == run_id)
    now = utcnow()
    cancelled = (await db.execute(update(Scan).where(Scan.id.in_(targets), Scan.status == "QUEUED")
                                  .values(status="CANCELLED", finished_at=now, cancel_requested_at=now,
                                          error="TASK_CANCELLED")
                                  .returning(Scan.id, Scan.asset_id, Scan.profile))).all()
    active = await db.execute(update(Scan).where(Scan.id.in_(targets), Scan.status == "RUNNING",
                                                Scan.cancel_requested_at.is_(None))
                              .values(cancel_requested_at=now))
    if not cancelled and not active.rowcount:
        raise HTTPException(409, "Task run is no longer active")
    if cancelled:
        await db.execute(update(ScanTaskTarget).where(ScanTaskTarget.scan_id.in_([row.id for row in cancelled]))
                         .values(status="CANCELLED", error="TASK_CANCELLED", result={"finished_at": now.isoformat()}))
        assets = [row.asset_id for row in cancelled if row.profile not in {"discovery", "connection_check"}]
        if assets:
            await db.execute(update(Asset).where(Asset.id.in_(assets)).values(last_scan_status="CANCELLED"))
    with bind_context(correlation_id=run.correlation_id or operation_id()):
        await audit(db, "scan_task.cancelled", "scan_task", task_id,
                    details={"run_id": run_id, "count": len(cancelled) + active.rowcount})
    await db.commit()


class ConnectionCheckSelection(BaseModel):
    addresses: list[IPvAnyAddress] = Field(min_length=1, max_length=10)
    credential_id: int | None = Field(default=None, gt=0)


@router.post("/{task_id}/connection-check", dependencies=[Depends(require_permission("scans:manage"))])
async def task_connection_check(task_id: int, data: ConnectionCheckSelection, db: AsyncSession = Depends(get_session)):
    task = await task_or_404(db, task_id)
    addresses = set(data.addresses)
    targets = {ip_address(address) for address in validated_targets(task.configuration["targets"])}
    if not addresses <= targets:
        raise HTTPException(422, "Select addresses configured in this task")
    ids = task_credential_ids(task.configuration)
    credential_id = data.credential_id or (ids[0] if ids else None)
    if credential_id not in ids:
        raise HTTPException(422, "Choose one of the task credentials")
    platform = task.configuration.get("platform")
    await validate_credentials(db, [credential_id], platform)
    credential = await db.get(Credential, credential_id)
    platform = platform or credential_platform(credential.type)
    db.expunge(credential)
    await db.rollback()
    results = await asyncio.gather(*(
        check_connection(Asset(ip_address=str(address), platform=platform), credential)
        for address in dict.fromkeys(data.addresses)
    ))
    await audit(db, "credential.connection_checked", "credential", credential_id,
                details={"task_id": task_id, "count": len(results)},
                outcome="success" if any(item.get("hostname") for item in results) else "failure")
    await db.commit()
    return {"items": results}


@router.get("/{task_id}/runs", dependencies=[Depends(require_permission("scans:read"))])
async def task_runs(task_id: int, db: Annotated[AsyncSession, Depends(get_session)],
                    limit: Annotated[int, Query(ge=1, le=100)] = 25,
                    offset: Annotated[int, Query(ge=0)] = 0,
                    status_group: Literal["collected"] | None = None):
    task = await task_or_404(db, task_id)
    query = select(ScanTaskRun).where(ScanTaskRun.task_id == task_id)
    if status_group == "collected":
        query = query.where(has_collected_targets())
    runs = (await db.scalars(query.order_by(ScanTaskRun.id.desc()).offset(offset).limit(limit))).all()
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    return {"task": task_document(task), "items": await summarize_runs(db, runs), "total": total}


async def run_details(db: AsyncSession, task_id: int, run_id: int) -> dict:
    run = await db.scalar(select(ScanTaskRun).where(ScanTaskRun.id == run_id, ScanTaskRun.task_id == task_id))
    if run is None:
        raise HTTPException(404, "Task run not found")
    rows = (await db.execute(
        select(ScanTaskTarget, effective_status).where(ScanTaskTarget.run_id == run_id).order_by(ScanTaskTarget.id)
    )).all()
    counts: dict[str, int] = {}
    targets = []
    for row, status in rows:
        counts[status] = counts.get(status, 0) + 1
        targets.append({"ip_address": row.ip_address, "scan_id": row.scan_id, "status": status,
                        "error": (reason_for(status) if status != "SKIPPED" else
                                  "TARGET_PLATFORM_MISMATCH" if (row.error or "").startswith("Asset platform is ")
                                  else "TARGET_SKIPPED"),
                        "result": row.result or {}})
    return {**run_document(run, counts), "targets_results": targets}


@router.get("/{task_id}/runs/{run_id}", dependencies=[Depends(require_permission("scans:read"))])
async def get_run(task_id: int, run_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    return await run_details(db, task_id, run_id)


@router.get("/{task_id}/runs/{run_id}/log.txt", response_class=PlainTextResponse, dependencies=[Depends(require_permission("scans:read"))])
async def download_log(task_id: int, run_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    run = await run_details(db, task_id, run_id)
    return PlainTextResponse(
        render_log(run), headers={
            "Content-Disposition": f'attachment; filename="scan-task-{task_id}-run-{run_id}.txt"',
            "Cache-Control": "no-store",
        },
    )


def render_log(run: dict) -> str:
    def line(value) -> str:
        # Keep each untrusted diagnostic on its own indented report line.
        return " ".join(clean_text(str(value)).split())

    def label(value: str) -> str:
        return value.replace("_", " ").lower()

    platform = run.get("platform")
    platform_label = {"windows": "windows (WinRM)", "linux": "linux (SSH)"}.get(platform, "Automatic")
    lines = [
        f"Inventory Scanner  |  Task #{run['task_id']}  |  Run #{run['id']}",
        "=" * 68,
        f"Task:          {line(run['name'])}",
        f"Queued at:     {run['created_at'].isoformat()}",
        f"Platform:      {platform_label}",
        f"Input targets: {line(run['targets'])}",
        f"Projects:      {line(', '.join(run['projects']) or '—')}",
        f"Tags:          {line(', '.join(run['tags']) or '—')}",
        f"Expanded IPs:  {len(run['targets_results'])}",
        "Status totals: " + ", ".join(f"{label(key)}: {value}" for key, value in sorted(run["counts"].items())),
        "",
        "PER-TARGET INVENTORY",
        "=" * 68,
    ]
    for target in run["targets_results"]:
        result = target["result"]
        lines.append(f"{target['ip_address']}  |  {label(target['status'])}")
        if target["scan_id"]:
            lines.append(f"  Scan: #{target['scan_id']}")
        for key in ("started_at", "finished_at", "hostname", "fqdn", "os"):
            if result.get(key):
                lines.append(f"  {label(key).capitalize()}: {line(result[key])}")
        if target["status"] in {"SUCCESS", "PARTIAL_SUCCESS"}:
            collected = {"software": result.get("software_count", 0), **result.get("collected", {})}
            lines.append("  Collected: " + ", ".join(f"{section}: {count}" for section, count in collected.items()))
            lines.append(f"  Collectors: {result.get('collectors_ok', 0)} successful, {result.get('collectors_failed', 0)} incomplete or failed")
        if target["error"]:
            lines.append(f"  Reason: {line(target['error'])}")
        for entry in result.get("stage_events", []):
            lines.append(f"  {line(diagnostic_line(entry))}")
        for attempt in result.get("credential_attempts", []):
            lines.append(f"  Credential #{attempt.get('credential_id', '—')}: {label(attempt['status'])}")
        for entry in result.get("coverage", []):
            lines.append(f"  - {line(entry['source'])} ({line(entry['collector'] or 'collector not available')}): {label(entry['status'] or 'unknown')}")
        for entry in result.get("collector_errors", []):
            lines.append(f"  ! {line(entry['collector'])}: {line(entry['error'])}")
        lines.append("")
    return "\n".join(lines) + "\n"
