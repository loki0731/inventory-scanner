"""Manage encrypted SSH and WinRM credentials."""

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import JSONB

from app.core.auth import require_permission
from app.core.security import encrypt_secret
from app.db.database import get_session
from app.db.models import Asset, Credential, Project, ScanTask, ScanTaskRun
from app.domain.task_credentials import task_credential_ids
from app.schemas import (
    CredentialCreate,
    CredentialOut,
    CredentialUpdate,
)

from app.services.audit import audit, changed
from app.services.catalogue_lock import lock_catalogue

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/credentials",
    tags=["Credentials"],
)


@router.get("", response_model=Dict[str, Any], dependencies=[Depends(require_permission("credentials:read"))])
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


async def validate_project(db: AsyncSession, name: str | None) -> None:
    if name is not None and await db.get(Project, name) is None:
        raise HTTPException(422, "Project not found")


@router.post("", response_model=CredentialOut, status_code=201, dependencies=[Depends(require_permission("credentials:manage"))])
async def create_credential(
    data: CredentialCreate,
    db: AsyncSession = Depends(get_session),
) -> CredentialOut:
    """Create a credential. The secret is encrypted before storage."""
    
    if data.project is not None:
        await lock_catalogue(db)
        await validate_project(db, data.project)
    obj = Credential(**data.model_dump(exclude={"secret"}))
    obj.encrypted_secret = encrypt_secret(data.secret)
    db.add(obj)
    
    try:
        await db.flush()
        await audit(db, "credential.created", "credential", obj.id, resource_name=obj.name)
        await db.commit()
    except Exception:
        logger.exception("Credential create failed", extra={"event_code": "DATABASE_OPERATION_FAILED"})
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Credential name already exists",
        )
    
    await db.refresh(obj)
    return obj


@router.put("/{credential_id}", response_model=CredentialOut, dependencies=[Depends(require_permission("credentials:manage"))])
async def update_credential(
    credential_id: int,
    data: CredentialUpdate,
    db: AsyncSession = Depends(get_session),
) -> CredentialOut:
    """Update a credential and encrypt any replacement secret."""
    logger.info(f"Updating credential {credential_id}")
    
    if "project" in data.model_fields_set:
        await lock_catalogue(db)
        await validate_project(db, data.project)

    obj = await db.get(Credential, credential_id)
    if not obj:
        logger.warning(f"Credential {credential_id} not found")
        raise HTTPException(status_code=404, detail="Credential not found")
    
    before = {key: getattr(obj, key) for key in ("name", "type", "port", "verify_tls", "use_https")}
    values = data.model_dump(exclude_unset=True)
    
    # Если обновляется пароль/ключ, шифруем его
    replacement = values.pop("secret", None)
    if replacement is not None:
        obj.encrypted_secret = encrypt_secret(replacement)
    
    # Применяем остальные изменения
    for key, value in values.items():
        setattr(obj, key, value)
    
    try:
        await audit(db, "credential.updated", "credential", credential_id, resource_name=obj.name,
                    details={"changes": changed(before, {key: getattr(obj, key) for key in before})})
        await db.commit()
    except Exception:
        logger.exception("Credential update failed", extra={"event_code": "DATABASE_OPERATION_FAILED"})
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Credential name already exists or other conflict",
        )
    
    await db.refresh(obj)
    logger.info(f"Credential {credential_id} updated successfully")
    return obj


@router.delete("/{credential_id}", status_code=204, dependencies=[Depends(require_permission("credentials:manage"))])
async def delete_credential(
    credential_id: int,
    db: AsyncSession = Depends(get_session),
) -> None:
    await lock_catalogue(db)
    credential = await db.get(Credential, credential_id, with_for_update=True)
    if credential is None:
        raise HTTPException(404, "Credential not found")

    for model in (ScanTask, ScanTaskRun):
        records = (await db.scalars(select(model).where(
            or_(model.configuration["credential_id"].as_integer() == credential_id,
                cast(model.configuration["credential_ids"], JSONB).contains([credential_id]))
        ))).all()
        for record in records:
            remaining = [value for value in task_credential_ids(record.configuration) if value != credential_id]
            record.configuration = {**record.configuration, "credential_ids": remaining,
                                    "credential_id": remaining[0] if remaining else None}

    assigned = await db.scalar(select(func.count()).select_from(Asset).where(
        Asset.credential_id == credential_id
    ))
    await db.delete(credential)
    await audit(db, "credential.deleted", "credential", credential_id,
                details={"unassigned_assets": assigned})
    await db.commit()
