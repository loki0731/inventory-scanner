"""
Host discovery — самостоятельный тип сканирования: только живость хостов
(nmap -sn, с защитой от сетевого false positive, см.
app.services.target_discovery), без учётных данных и без создания активов.

Прогон выполняется синхронно в рамках запроса (как и discovery-шаг перед
инвентаризацией подсети в scan_tasks.py) — nmap -sn по разумной подсети
укладывается в тот же таймаут 45с, очередь воркеров тут не нужна.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.logging import bind_context, operation_id
from app.db.database import get_session
from app.db.models import DiscoveryRun, utcnow
from app.services.audit import audit
from app.services.target_discovery import TargetDiscoveryError, run_host_discovery

router = APIRouter(prefix="/api/v1/discovery-runs")


class DiscoveryRunCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] | None = None
    targets: str = Field(min_length=1, max_length=65536)


def run_document(run: DiscoveryRun) -> dict:
    return {
        "id": run.id, "name": run.name, "targets": run.targets, "status": run.status,
        "total": run.total, "alive_count": run.alive_count,
        "false_positive_guard": run.false_positive_guard,
        "results": run.results, "error": run.error,
        "correlation_id": run.correlation_id,
        "started_at": run.started_at, "finished_at": run.finished_at,
    }


@router.get("", dependencies=[Depends(require_permission("scans:read"))])
async def list_runs(
    db: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    runs = (await db.scalars(
        select(DiscoveryRun).order_by(DiscoveryRun.id.desc()).offset(offset).limit(limit)
    )).all()
    total = await db.scalar(select(func.count()).select_from(DiscoveryRun))
    return {"items": [run_document(run) for run in runs], "total": total}


@router.get("/{run_id}", dependencies=[Depends(require_permission("scans:read"))])
async def get_run(run_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    run = await db.get(DiscoveryRun, run_id)
    if run is None:
        raise HTTPException(404, "Discovery run not found")
    return run_document(run)


@router.post("", dependencies=[Depends(require_permission("scans:manage"))])
async def create_run(data: DiscoveryRunCreate, db: Annotated[AsyncSession, Depends(get_session)]):
    correlation_id = operation_id()
    run = DiscoveryRun(name=data.name, targets=data.targets, status="RUNNING", started_at=utcnow(),
                        correlation_id=correlation_id)
    db.add(run)
    await db.flush()
    run_id = run.id
    with bind_context(correlation_id=correlation_id):
        try:
            summary = await run_host_discovery(data.targets)
        except ValueError as exc:
            run.status = "FAILED"
            run.error = str(exc)
            run.finished_at = utcnow()
            await audit(db, "discovery_run.failed", "discovery_run", run_id, outcome="failure",
                        details={"reason_code": "INVALID_TARGETS"})
            await db.commit()
            raise HTTPException(422, str(exc)) from exc
        except TargetDiscoveryError as exc:
            run.status = "FAILED"
            run.error = str(exc)
            run.finished_at = utcnow()
            await audit(db, "discovery_run.failed", "discovery_run", run_id, outcome="failure",
                        details={"reason_code": "NMAP_FAILED"})
            await db.commit()
            raise HTTPException(502, str(exc)) from exc

        run.status = "SUCCESS"
        run.total = summary.total
        run.alive_count = summary.alive
        run.false_positive_guard = summary.false_positive_guard_triggered
        run.results = [
            {"ip_address": item.ip_address, "alive": item.alive, "reason": item.reason, "rechecked": item.rechecked}
            for item in summary.results
        ]
        run.finished_at = utcnow()
        await audit(db, "discovery_run.completed", "discovery_run", run_id, resource_name=run.name,
                    details={"count": summary.alive})
    await db.commit()
    await db.refresh(run)
    return run_document(run)


@router.delete("/{run_id}", dependencies=[Depends(require_permission("scans:manage"))])
async def delete_run(run_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    run = await db.get(DiscoveryRun, run_id)
    if run is None:
        raise HTTPException(404, "Discovery run not found")
    await db.delete(run)
    await audit(db, "discovery_run.deleted", "discovery_run", run_id, resource_name=run.name)
    await db.commit()
    return {"status": "deleted"}
