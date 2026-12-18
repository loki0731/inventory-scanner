"""Asset-scoped script records, inventory checks and execution history."""
import json
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.db.database import get_session
from app.db.models import Asset, AssetScript, AssetScriptResult, InventorySnapshot, utcnow
from app.domain.inventory_checks import InventoryCheckDefinition, evaluate_inventory_checks
from app.services.inventory_projection import inventory_software
from app.services.audit import audit

router = APIRouter(prefix="/api/v1/assets/{asset_id}/scripts", dependencies=[Depends(require_permission("inventory:read"))])
Session = Annotated[AsyncSession, Depends(get_session)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class ScriptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    language: Literal["powershell", "bash", "other", "inventory_check"]
    script_text: str = Field(min_length=1, max_length=65536)

    @field_validator("name", "script_text")
    @classmethod
    def validate_text(cls, value):
        if "\x00" in value or not value.strip():
            raise ValueError("Provide non-empty text without NUL characters")
        return value

    @model_validator(mode="after")
    def validate_check_definition(self):
        if self.language == "inventory_check":
            InventoryCheckDefinition.model_validate_json(self.script_text)
        return self


class ScriptOut(ScriptInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


class ResultInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Name
    status: Literal["SUCCESS", "FAILED", "TIMEOUT", "CANCELLED"]
    exit_code: int | None = Field(default=None, ge=-2147483648, le=2147483647)
    stdout: str = Field(default="", max_length=262144)
    stderr: str = Field(default="", max_length=262144)
    executed_at: AwareDatetime

    @field_validator("source", "stdout", "stderr")
    @classmethod
    def reject_nul(cls, value):
        if "\x00" in value:
            raise ValueError("NUL characters are not supported")
        return value


class ResultOut(ResultInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


async def asset_or_404(db, asset_id):
    if await db.get(Asset, asset_id) is None:
        raise HTTPException(404, "Asset not found")


async def script_or_404(db, asset_id, script_id):
    script = await db.scalar(select(AssetScript).where(AssetScript.id == script_id, AssetScript.asset_id == asset_id))
    if script is None:
        raise HTTPException(404, "Script not found")
    return script


@router.get("", dependencies=[Depends(require_permission("assets:read"))])
async def list_scripts(asset_id: int, db: Session, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    await asset_or_404(db, asset_id)
    query = select(AssetScript).where(AssetScript.asset_id == asset_id)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    scripts = (await db.scalars(query.order_by(AssetScript.id.desc()).limit(limit).offset(offset))).all()
    return {"items": [ScriptOut.model_validate(script) for script in scripts], "total": total}


@router.post("", response_model=ScriptOut, status_code=201, dependencies=[Depends(require_permission("assets:manage"))])
async def add_script(asset_id: int, data: ScriptInput, db: Session):
    await asset_or_404(db, asset_id)
    script = AssetScript(asset_id=asset_id, **data.model_dump())
    db.add(script)
    await db.flush()
    await audit(db, "asset_script.created", "asset_script", script.id, details={"asset_id": asset_id})
    await db.commit()
    return script


@router.get("/{script_id}/results", dependencies=[Depends(require_permission("assets:read"))])
async def list_results(asset_id: int, script_id: int, db: Session, limit: int = Query(10, ge=1, le=25), offset: int = Query(0, ge=0)):
    await script_or_404(db, asset_id, script_id)
    query = select(AssetScriptResult).where(AssetScriptResult.script_id == script_id)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    results = (await db.scalars(query.order_by(AssetScriptResult.executed_at.desc(), AssetScriptResult.id.desc()).limit(limit).offset(offset))).all()
    return {"items": [ResultOut.model_validate(result) for result in results], "total": total}


@router.post("/{script_id}/results", response_model=ResultOut, status_code=201, dependencies=[Depends(require_permission("assets:manage"))])
async def import_result(asset_id: int, script_id: int, data: ResultInput, db: Session):
    await script_or_404(db, asset_id, script_id)
    result = AssetScriptResult(script_id=script_id, **data.model_dump())
    db.add(result)
    await db.flush()
    await audit(db, "asset_script.result_imported", "asset_script", script_id, details={"asset_id": asset_id, "status": result.status})
    await db.commit()
    return result


@router.post("/{script_id}/evaluate", response_model=ResultOut, status_code=201, dependencies=[Depends(require_permission("assets:manage"))])
async def evaluate_script(asset_id: int, script_id: int, db: Session):
    script = await script_or_404(db, asset_id, script_id)
    if script.language != "inventory_check":
        raise HTTPException(422, "Choose an inventory check to evaluate saved inventory")
    try:
        definition = InventoryCheckDefinition.model_validate_json(script.script_text)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid inventory check definition") from exc
    asset = await db.get(Asset, asset_id)
    snapshot = await db.scalar(select(InventorySnapshot).where(InventorySnapshot.asset_id == asset_id)
                               .order_by(InventorySnapshot.id.desc()).limit(1))
    now = utcnow()
    if snapshot is None:
        result = AssetScriptResult(script_id=script_id, source="Inventory snapshot", status="FAILED",
                                   stdout="", stderr="No inventory snapshot has been collected for this asset.", executed_at=now)
    else:
        software = inventory_software(asset, snapshot, now)
        payload = snapshot.payload
        if (asset.last_scan_status in {"FAILED", "AUTH_FAILED", "UNREACHABLE", "TIMEOUT", "CANCELLED"}
                or snapshot.collected_at < now - timedelta(seconds=asset.scan_interval)
                or any(item.get("observation_status") == "STALE" for item in software)):
            payload = {**payload, "complete": False}
        checks = evaluate_inventory_checks(definition, payload, software)
        result = AssetScriptResult(script_id=script_id, source=f"Inventory snapshot #{snapshot.id} ({snapshot.collected_at.isoformat()})",
                                   status="SUCCESS" if all(check["status"] == "PASS" for check in checks) else "FAILED",
                                   stdout=json.dumps({"checks": checks}, indent=2, ensure_ascii=False), stderr="", executed_at=now)
    db.add(result)
    await db.flush()
    await audit(db, "asset_script.check_evaluated", "asset_script", script_id, details={"asset_id": asset_id, "status": result.status})
    await db.commit()
    return result
