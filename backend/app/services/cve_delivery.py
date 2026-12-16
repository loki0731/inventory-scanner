"""Deliver immutable inventory snapshots to the CVE Monitor import API."""
import asyncio
import logging
from datetime import timedelta
from uuid import UUID, uuid5

import httpx
from sqlalchemy import select

from app.core.logging import event
from app.core.config import settings
from app.db.database import SessionLocal
from app.db.models import Asset, InventoryFeedState, InventorySnapshot, SnapshotDelivery, utcnow
from app.services.inventory_export import ExportHeader, project_asset

log = logging.getLogger(__name__)


async def deliver_snapshot(client: httpx.AsyncClient) -> bool:
    url = settings.cve_monitor_import_url
    if not url:
        return False

    async with SessionLocal.begin() as db:
        item = await db.scalar(select(SnapshotDelivery).where(
            SnapshotDelivery.delivered_at.is_(None), SnapshotDelivery.next_attempt_at <= utcnow(),
        ).order_by(SnapshotDelivery.next_attempt_at, SnapshotDelivery.snapshot_id)
          .with_for_update(skip_locked=True).limit(1))
        if item is None:
            return False
        item.attempts += 1
        snapshot = await db.get(InventorySnapshot, item.snapshot_id)
        asset = await db.get(Asset, snapshot.asset_id)
        namespace = UUID((await db.get(InventoryFeedState, 1)).scanner_instance_id)
        header = ExportHeader(
            schema_version="1.0", export_id=uuid5(namespace, f"cve-delivery:{snapshot.id}"),
            exported_at=snapshot.collected_at, source="inventory-scanner",
        )
        try:
            exported = await project_asset(db, asset, namespace, snapshot, snapshot.collected_at)
            headers = {}
            if settings.cve_monitor_token:
                headers["Authorization"] = "Bearer " + settings.cve_monitor_token.get_secret_value()
            response = await client.post(url, params={"source_id": str(namespace)}, headers=headers, json={
                **header.model_dump(mode="json"), "assets": [exported.model_dump(mode="json")],
            })
            response.raise_for_status()
            if "new_snapshots" not in response.json() and not response.json().get("duplicate"):
                raise ValueError("Invalid CVE Monitor import response")
        except httpx.HTTPStatusError as failure:
            item.last_error = f"HTTP {failure.response.status_code}"
        except (httpx.RequestError, ValueError) as failure:
            item.last_error = type(failure).__name__
        else:
            item.last_error = None
            item.delivered_at = utcnow()
            event(log, logging.INFO, "CVE_DELIVERY_COMPLETED", "Inventory snapshot delivered",
                  correlation_id=str(header.export_id), scan_id=snapshot.scan_id, asset_id=asset.id, attempt=item.attempts)
        if item.delivered_at is None:
            event(log, logging.WARNING, "CVE_DELIVERY_RETRY", "Inventory delivery will be retried",
                  correlation_id=str(header.export_id), scan_id=snapshot.scan_id, asset_id=asset.id,
                  attempt=item.attempts, error_code=item.last_error)
            item.next_attempt_at = utcnow() + timedelta(seconds=min(3600, 15 * 2 ** min(item.attempts, 8)))
        return True


async def delivery_worker(stopping: asyncio.Event) -> None:
    if not settings.cve_monitor_import_url:
        return
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        while not stopping.is_set():
            try:
                if await deliver_snapshot(client):
                    continue
            except Exception:
                event(log, logging.ERROR, "CVE_DELIVERY_FAILED", "Inventory delivery pass failed", exc_info=True)
            try:
                await asyncio.wait_for(stopping.wait(), 5)
            except TimeoutError:
                continue
