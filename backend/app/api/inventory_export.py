"""Browser download endpoints for inventory files."""

import logging
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.core.auth import require_permission
from app.core.logging import event
from app.services.audit import audit
from app.db.database import get_session
from app.db.models import InventorySnapshot, Scan
from app.services.inventory_export import (
    DatabaseID, ExportError, ExportPreview, ExportSelection, generate_export,
)

router = APIRouter(
    prefix="/api/v1/exports/inventory",
    tags=["Inventory files"],
)
logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_session)]


@router.post("/preview", response_model=ExportPreview, dependencies=[Depends(require_permission("exports:read"))])
async def preview(selection: ExportSelection, db: DB):
    try:
        return await generate_export(db, selection, preview=True)
    except ExportError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post(
    "/download",
    response_class=StreamingResponse,
    responses={
        200: {"description": "UTF-8 inventory JSON attachment", "content": {"application/json": {}}},
        413: {"description": "Export exceeds configured size limit"},
    },
    dependencies=[Depends(require_permission("exports:read"))],
)
async def download(selection: ExportSelection, db: DB):
    started = monotonic()
    try:
        file, size, export_id = await generate_export(db, selection)
    except ExportError as exc:
        event(logger, logging.WARNING, "INVENTORY_EXPORT_FAILED", "Inventory export failed",
              http_status=exc.status, duration_ms=round((monotonic() - started) * 1000))
        raise HTTPException(exc.status, str(exc)) from exc
    try:
        await audit(db, "inventory.exported", "inventory_export", export_id, details={"format": "json"})
        await db.commit()
    except Exception:
        file.close()
        raise
    event(logger, logging.INFO, "INVENTORY_EXPORT_COMPLETED", "Inventory export prepared",
          export_id=str(export_id), duration_ms=round((monotonic() - started) * 1000))

    def chunks():
        try:
            while chunk := file.read(128 * 1024):
                yield chunk
        finally:
            file.close()

    return StreamingResponse(
        chunks(), media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="inventory-{export_id}.json"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(file.close),
    )


@router.get("/snapshots", dependencies=[Depends(require_permission("exports:read"))])
async def snapshots(
    db: DB, asset_id: DatabaseID,
    before_id: DatabaseID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    query = select(InventorySnapshot.id, InventorySnapshot.collected_at, Scan.status).join(
        Scan, InventorySnapshot.scan_id == Scan.id,
    ).where(InventorySnapshot.asset_id == asset_id)
    if before_id is not None:
        query = query.where(InventorySnapshot.id < before_id)
    rows = (await db.execute(query.order_by(InventorySnapshot.id.desc()).limit(limit + 1))).all()
    return {
        "items": [
            {"snapshot_id": row.id, "collected_at": row.collected_at, "status": row.status}
            for row in rows[:limit]
        ],
        "next_before_id": rows[limit - 1].id if len(rows) > limit else None,
    }
