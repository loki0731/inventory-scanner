"""Saved automation scripts and their executions against inventory assets."""
import logging
from typing import Annotated, Any

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.security import decrypt_secret
from app.db.database import get_session
from app.db.models import Asset, AutomationScript, Credential, ScriptRun
from app.domain.task_credentials import credential_platform
from app.schemas import (
    AutomationScriptCreate,
    AutomationScriptOut,
    AutomationScriptUpdate,
    Platform,
    ScriptRunCreate,
    ScriptRunOut,
)
from app.services.audit import audit
from app.services.script_execution import run_script

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Automation scripts"])

READ = Depends(require_permission("automation:read"))
MANAGE = Depends(require_permission("automation:manage"))


async def script_or_404(db: AsyncSession, script_id: int) -> AutomationScript:
    script = await db.get(AutomationScript, script_id)
    if script is None:
        raise HTTPException(404, "Script not found")
    return script


@router.get("/automation-scripts", response_model=dict[str, Any], dependencies=[READ])
async def list_scripts(
    db: Annotated[AsyncSession, Depends(get_session)],
    platform: Platform | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    query = select(AutomationScript)
    if platform is not None:
        query = query.where(AutomationScript.platform == platform.value)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await db.scalars(
        query.order_by(AutomationScript.built_in.desc(), AutomationScript.name).limit(limit).offset(offset)
    )).all()
    return {
        "items": [AutomationScriptOut.model_validate(row) for row in rows],
        "total": total or 0, "limit": limit, "offset": offset,
    }


@router.post("/automation-scripts", response_model=AutomationScriptOut, status_code=201, dependencies=[MANAGE])
async def create_script(data: AutomationScriptCreate, db: Annotated[AsyncSession, Depends(get_session)]):
    script = AutomationScript(**data.model_dump())
    db.add(script)
    try:
        await db.flush()
        await audit(db, "automation_script.created", "automation_script", script.id, resource_name=script.name)
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Automation script create failed", extra={"event_code": "DATABASE_OPERATION_FAILED"})
        raise HTTPException(409, "A script with this name already exists for this platform")
    return script


@router.put("/automation-scripts/{script_id}", response_model=AutomationScriptOut, dependencies=[MANAGE])
async def update_script(script_id: int, data: AutomationScriptUpdate, db: Annotated[AsyncSession, Depends(get_session)]):
    script = await script_or_404(db, script_id)
    updates = data.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(script, key, value)
    try:
        await db.flush()
        await audit(db, "automation_script.updated", "automation_script", script.id, resource_name=script.name)
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(409, "A script with this name already exists for this platform")
    return script


@router.delete("/automation-scripts/{script_id}", status_code=204, dependencies=[MANAGE])
async def delete_script(script_id: int, db: Annotated[AsyncSession, Depends(get_session)]):
    script = await script_or_404(db, script_id)
    await db.delete(script)
    await audit(db, "automation_script.deleted", "automation_script", script_id, resource_name=script.name)
    await db.commit()


@router.get("/assets/{asset_id}/script-runs", response_model=dict[str, Any], dependencies=[READ])
async def list_script_runs(
    asset_id: int, db: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25, offset: Annotated[int, Query(ge=0)] = 0,
):
    if await db.get(Asset, asset_id) is None:
        raise HTTPException(404, "Asset not found")
    total = await db.scalar(select(func.count()).select_from(ScriptRun).where(ScriptRun.asset_id == asset_id))
    rows = (await db.scalars(
        select(ScriptRun).where(ScriptRun.asset_id == asset_id)
        .order_by(ScriptRun.id.desc()).limit(limit).offset(offset)
    )).all()
    return {
        "items": [ScriptRunOut.model_validate(row) for row in rows],
        "total": total or 0, "limit": limit, "offset": offset,
    }


@router.post("/assets/{asset_id}/script-runs", response_model=ScriptRunOut, status_code=201, dependencies=[MANAGE])
async def execute_script(asset_id: int, data: ScriptRunCreate, db: Annotated[AsyncSession, Depends(get_session)]):
    asset = await db.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(404, "Asset not found")
    script = await script_or_404(db, data.script_id)
    if script.platform != asset.platform:
        raise HTTPException(400, f"This script is for {script.platform}; the asset platform is {asset.platform}")

    credential_id = data.credential_id or asset.credential_id
    if credential_id is None:
        raise HTTPException(400, "This asset has no credential assigned. Choose one explicitly.")
    credential = await db.get(Credential, credential_id)
    if credential is None:
        raise HTTPException(400, "Credential not found")
    if credential_platform(credential.type) != Platform(script.platform):
        raise HTTPException(400, "The chosen credential's type doesn't match the script's platform")
    try:
        secret = decrypt_secret(credential.encrypted_secret)
    except InvalidTag as exc:
        raise HTTPException(400, "Saved credential could not be decrypted. Check the scanner encryption key.") from exc

    run = await run_script(asset, script, credential, secret)
    db.add(run)
    await db.flush()
    await audit(db, "automation_script.executed", "asset", asset.id, resource_name=asset.hostname,
                outcome="success" if run.status in {"SUCCESS", "PARTIAL_SUCCESS"} else "failure",
                details={"asset_id": asset.id, "credential_id": credential.id, "status": run.status})
    await db.commit()
    return run
