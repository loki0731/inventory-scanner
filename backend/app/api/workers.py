"""Segment-scoped transport for remote credentialed inventory workers."""
from datetime import timedelta
from hmac import compare_digest
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from app.core.logging import bind_context
from app.services.audit import audit
from app.core.config import settings
from app.core.security import decrypt_secret
from app.db.database import SessionLocal, scan_lock_engine
from app.db.models import Asset, Credential, Scan, ScanTaskRun, ScanTaskTarget, utcnow
from app.domain.task_credentials import credential_platform, task_credential_ids
from app.services.scan_queue import _finish_scan, _try_asset_lock, claim_scan
from app.services.scan_service import ScanResult

router = APIRouter(prefix="/api/v1/workers/{segment}", tags=["Segment workers"])


async def authorize_worker(
    request: Request, segment: str, authorization: Annotated[str, Header()] = "",
) -> str:
    token = settings.remote_worker_tokens.get(segment)
    scheme, _, supplied = authorization.partition(" ")
    if request.url.scheme != "https" or not token or scheme.lower() != "bearer" or not compare_digest(
        supplied.encode(), token.get_secret_value().encode(),
    ):
        raise HTTPException(401, "A segment worker credential over HTTPS is required")
    return segment


class ClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=100)


class WorkerResult(BaseModel):
    status: Literal["SUCCESS", "PARTIAL_SUCCESS", "FAILED", "TIMEOUT", "AUTH_FAILED", "UNREACHABLE", "CANCELLED"]
    error: str | None = Field(default=None, max_length=4000)
    collectors_ok: int = Field(default=0, ge=0)
    collectors_failed: int = Field(default=0, ge=0)
    payload: dict | None = None
    credential_attempts: list[dict] = Field(default_factory=list, max_length=50)
    stage_events: list[dict] = Field(default_factory=list, max_length=300)


async def _owned_scan(db, scan_id: int, segment: str, token: str, *, lock: bool = True):
    query = select(Scan).join(Asset, Asset.id == Scan.asset_id).where(
        Scan.id == scan_id, Scan.worker_claim == token, Asset.segment == segment,
    )
    if lock:
        query = query.with_for_update(of=Scan)
    scan = await db.scalar(query)
    if scan is None or (scan.status == "RUNNING" and scan.worker_expires_at <= utcnow()):
        raise HTTPException(409, "Worker claim expired")
    return scan


@router.post("/claim")
async def claim(data: ClaimRequest, segment: Annotated[str, Depends(authorize_worker)]):
    async with scan_lock_engine.begin() as connection:
        scan = await claim_scan(connection, segment=segment, worker_id=data.worker_id)
    if not scan:
        return None
    async with SessionLocal.begin() as db:
        asset = await db.get(Asset, scan.asset_id)
        if asset.segment != segment:
            raise HTTPException(409, "Asset segment changed while claiming the job")
        task = (await db.execute(select(ScanTaskRun.configuration, ScanTaskRun.task_id, ScanTaskTarget.ip_address).join(
            ScanTaskTarget, ScanTaskTarget.run_id == ScanTaskRun.id,
        ).where(ScanTaskTarget.scan_id == scan.id))).one_or_none()
        configuration = task.configuration if task else None
        ids = task_credential_ids(configuration or {"credential_id": asset.credential_id})
        automatic = task is not None and configuration.get("platform") is None
        if automatic and task.ip_address != asset.ip_address:
            ids = []
        credentials = []
        for credential_id in ids:
            credential = await db.get(Credential, credential_id)
            if credential is None:
                continue
            if automatic and not asset.pending_discovery and credential_platform(credential.type) != asset.platform:
                continue
            try:
                secret = decrypt_secret(credential.encrypted_secret)
            except Exception:
                continue
            with bind_context(correlation_id=scan.correlation_id, actor_type="service"):
                await audit(db, "credential.dispatched", "credential", credential.id,
                            details={"scan_id": scan.id, "asset_id": asset.id})
            credentials.append({
                "id": credential.id, "type": credential.type, "username": credential.username,
                "port": credential.port, "domain": credential.domain, "verify_tls": credential.verify_tls,
                "use_https": credential.use_https, "secret": secret,
            })
        return {
            "scan_id": scan.id, "correlation_id": scan.correlation_id, "attempt": scan.attempt,
            "task_id": task.task_id if task else None, "claim": scan.worker_claim, "started_at": scan.started_at,
            "profile": scan.profile, "automatic_platform": automatic, "asset": {
                "id": asset.id, "ip_address": asset.ip_address, "hostname": asset.hostname,
                "platform": asset.platform, "segment": asset.segment, "pending_discovery": asset.pending_discovery,
                "portable_paths": (configuration or {}).get("portable_paths") or asset.portable_paths,
            }, "credentials": credentials,
        }


@router.post("/{scan_id}/heartbeat")
async def heartbeat(scan_id: int, segment: Annotated[str, Depends(authorize_worker)],
                    worker_claim: Annotated[str, Header()]):
    async with SessionLocal.begin() as db:
        scan = await _owned_scan(db, scan_id, segment, worker_claim)
        if scan.status != "RUNNING":
            raise HTTPException(409, "Worker claim is closed")
        scan.worker_expires_at = utcnow() + timedelta(seconds=90)
        return {"cancel": scan.cancel_requested_at is not None}


@router.post("/{scan_id}/result")
async def complete(scan_id: int, request: Request, segment: Annotated[str, Depends(authorize_worker)],
                   worker_claim: Annotated[str, Header()]):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > settings.inventory_export_max_bytes:
            raise HTTPException(413, "Inventory result exceeds the size limit")
        content.extend(chunk)
    try:
        result = WorkerResult.model_validate_json(content)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid regional worker result") from exc
    inventory = result.payload
    if inventory is not None and not (
        isinstance(inventory.get("software"), list) and isinstance(inventory.get("asset"), dict)
        and isinstance(inventory.get("coverage"), dict)
    ):
        raise HTTPException(422, "Result lacks the required inventory sections")
    async with SessionLocal() as db:
        scan = await _owned_scan(db, scan_id, segment, worker_claim, lock=False)
        if scan.status != "RUNNING":
            return {"status": scan.status}
        if (result.status in {"SUCCESS", "PARTIAL_SUCCESS"}
                and scan.profile not in {"discovery", "connection_check"} and inventory is None):
            raise HTTPException(422, "An inventory result is required for this profile")
        asset_id = scan.asset_id
    async with scan_lock_engine.begin() as connection:
        if not await connection.scalar(_try_asset_lock(asset_id)):
            raise HTTPException(409, "Asset is busy")
        await _finish_scan(connection, scan_id, ScanResult(**result.model_dump()), worker_claim=worker_claim)
    async with SessionLocal() as db:
        scan = await _owned_scan(db, scan_id, segment, worker_claim, lock=False)
        return {"status": scan.status}
