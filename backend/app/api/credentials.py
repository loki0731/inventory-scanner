"""Manage encrypted SSH and WinRM credentials."""

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_api_token
from app.core.security import encrypt_secret
from app.db.database import get_session
from app.db.models import Asset, Credential, Scan, ScanTaskRun, ScanTaskTarget
from app.schemas import (
    CredentialCreate,
    CredentialOut,
    CredentialUpdate,
)

from app.services.audit import audit

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/credentials",
    tags=["Credentials"],
    dependencies=[Depends(require_api_token)],
)


@router.get("", response_model=Dict[str, Any])
async def list_credentials(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_session),
) -> Dict[str, Any]:
    total = await db.scalar(
        select(func.count()).select_from(Credential)
    )

    rows = (
        await db.execute(
            select(Credential)
            .order_by(Credential.id)
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()

    return {
        "items": [CredentialOut.model_validate(row) for row in rows],
        "total": total or 0,
        "limit": limit,
        "offset": offset,
    }


@router.post("", response_model=CredentialOut, status_code=201)
async def create_credential(
    data: CredentialCreate,
    db: AsyncSession = Depends(get_session),
) -> CredentialOut:
    """Create a credential. The secret is encrypted before storage."""
    logger.info(f"Creating credential: {data.name} (type={data.type})")
    
    obj = Credential(**data.model_dump(exclude={"secret"}))
    obj.encrypted_secret = encrypt_secret(data.secret)
    db.add(obj)
    
    try:
        await db.commit()
    except Exception as e:
        logger.error(f"Failed to create credential {data.name}: {e}")
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Credential name already exists",
        )
    
    await db.refresh(obj)
    logger.info(f"Credential {data.name} created successfully")
    return obj


@router.put("/{credential_id}", response_model=CredentialOut)
async def update_credential(
    credential_id: int,
    data: CredentialUpdate,
    db: AsyncSession = Depends(get_session),
) -> CredentialOut:
    """Update a credential and encrypt any replacement secret."""
    logger.info(f"Updating credential {credential_id}")
    
    obj = await db.get(Credential, credential_id)
    if not obj:
        logger.warning(f"Credential {credential_id} not found")
        raise HTTPException(status_code=404, detail="Credential not found")
    
    values = data.model_dump(exclude_unset=True)
    
    # Если обновляется пароль/ключ, шифруем его
    if "secret" in values and values["secret"] is not None:
        logger.debug(f"Updating secret for credential {credential_id}")
        obj.encrypted_secret = encrypt_secret(values.pop("secret"))
    
    # Применяем остальные изменения
    for key, value in values.items():
        setattr(obj, key, value)
    
    try:
        await db.commit()
    except Exception as e:
        logger.error(f"Failed to update credential {credential_id}: {e}")
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Credential name already exists or other conflict",
        )
    
    await db.refresh(obj)
    logger.info(f"Credential {credential_id} updated successfully")
    return obj


@router.delete("/{credential_id}", status_code=204)
async def delete_credential(
    credential_id: int,
    db: AsyncSession = Depends(get_session),
    detach: bool = False,
) -> None:
    credential = await db.get(Credential, credential_id, with_for_update=True)
    if credential is None:
        raise HTTPException(404, "Credential not found")

    assigned = (await db.scalars(
        select(Asset.id).where(Asset.credential_id == credential_id).order_by(Asset.id).with_for_update()
    )).all()
    if assigned and not detach:
        raise HTTPException(409, "Credential is assigned to an asset")

    active_asset_scan = await db.scalar(
        select(Scan.id).where(Scan.asset_id.in_(assigned), Scan.status.in_(("QUEUED", "RUNNING"))).limit(1)
    ) if assigned else None
    active_task_scan = await db.scalar(
        select(ScanTaskTarget.id).join(ScanTaskRun).where(
            ScanTaskRun.configuration["credential_id"].as_integer() == credential_id,
            ScanTaskTarget.scan_id.is_not(None),
            ScanTaskTarget.status.in_(("QUEUED", "RUNNING")),
        ).limit(1)
    )
    if active_asset_scan is not None or active_task_scan is not None:
        raise HTTPException(409, "Cancel active scans before deleting this credential")

    await db.delete(credential)
    await audit(db, "credential.deleted", "credential", credential_id,
                details={"unassigned_assets": len(assigned)})
    await db.commit()
