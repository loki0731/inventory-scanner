"""Run the credentialed collection engine inside a managed network segment."""
import asyncio
import logging
import os
import secrets
from dataclasses import asdict
from datetime import datetime
from urllib.parse import quote, urlsplit

import httpx

# The isolated worker has no access to the controller's credential key.
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", secrets.token_urlsafe(32) + "=")

from app.core.logging import bind_context, configure_logging, event
from app.core.config import settings
from app.db.models import Asset, Credential
from app.services.scan_service import ScanResult, collect_by_credential_platform, collect_for_target

log = logging.getLogger(__name__)


async def _heartbeat(client, path, headers, collection):
    while not collection.done():
        await asyncio.sleep(20)
        if collection.done():
            return
        try:
            response = await client.post(path + "/heartbeat", headers=headers)
            if response.status_code == 409 or (response.is_success and response.json().get("cancel")):
                collection.cancel()
                return
        except httpx.RequestError:
            log.warning("Worker heartbeat could not reach the controller")


async def _run_job(client: httpx.AsyncClient, job: dict):
    with bind_context(correlation_id=job.get("correlation_id"), scan_id=job["scan_id"], asset_id=job["asset"]["id"],
                      task_id=job.get("task_id"), attempt=job.get("attempt")):
        event(log, logging.INFO, "REMOTE_SCAN_STARTED", "Segment worker started collecting")
        await _collect_job(client, job)


async def _collect_job(client: httpx.AsyncClient, job: dict):
    asset = Asset(**job["asset"])
    credentials = {}
    for entry in job["credentials"]:
        values = dict(entry)
        secret = values.pop("secret")
        credential = Credential(**values)
        credentials[credential.id] = (credential, secret)
    scan_id = job["scan_id"]
    path = "/" + str(scan_id)
    headers = {"Worker-Claim": job["claim"]}
    started = datetime.fromisoformat(job["started_at"])
    if job.get("automatic_platform"):
        credential_types = {credential_id: credential.type for credential_id, (credential, _) in credentials.items()}
        work = collect_by_credential_platform(
            asset, scan_id, started, job["profile"], asset.portable_paths, list(credentials), credential_types, credentials,
        )
    else:
        work = collect_for_target(asset, scan_id, started, job["profile"], asset.portable_paths, list(credentials), credentials)
    collection = asyncio.create_task(work)
    heartbeat = asyncio.create_task(_heartbeat(client, path, headers, collection))
    try:
        budget = settings.scan_timeout * max(1, len(credentials) + 1)
        result = await asyncio.wait_for(collection, timeout=budget)
    except TimeoutError:
        result = ScanResult("TIMEOUT", "Segment worker exceeded scan time limit")
    except asyncio.CancelledError:
        result = ScanResult("CANCELLED", "Segment worker stopped collecting")
    except Exception:
        result = ScanResult("FAILED", "Segment worker could not collect inventory")
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)
    for attempt in range(3):
        try:
            response = await client.post(path + "/result", headers=headers, json=asdict(result))
            if response.status_code == 409:
                return
            response.raise_for_status()
            return
        except (httpx.RequestError, httpx.HTTPStatusError):
            if attempt == 2:
                log.error("Could not deliver result for scan %s", scan_id)
            else:
                await asyncio.sleep(2 ** attempt)


async def main():
    controller = os.environ["KAGE_CONTROLLER_URL"].rstrip("/")
    if urlsplit(controller).scheme != "https":
        raise ValueError("KAGE_CONTROLLER_URL must use HTTPS")
    segment = quote(os.environ["KAGE_WORKER_SEGMENT"], safe="")
    token = os.environ["KAGE_WORKER_TOKEN"]
    worker_id = os.environ["KAGE_WORKER_ID"]
    async with httpx.AsyncClient(
        base_url=f"{controller}/api/v1/workers/{segment}", headers={"Authorization": f"Bearer {token}"},
        timeout=30, follow_redirects=False,
    ) as client:
        while True:
            try:
                response = await client.post("/claim", json={"worker_id": worker_id})
                response.raise_for_status()
                job = response.json()
                if job:
                    await _run_job(client, job)
                    continue
            except (httpx.RequestError, httpx.HTTPStatusError):
                log.warning("Segment worker could not claim a job")
            await asyncio.sleep(3)


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
