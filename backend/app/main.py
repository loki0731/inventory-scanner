"""FastAPI application for asset inventory and scan orchestration."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.accounts import access_router, auth_router
from app.api.assets import router as assets_router
from app.api.automation_scripts import router as automation_scripts_router
from app.api.credentials import router as credentials_router
from app.api.scans import router as scans_router
from app.api.scan_tasks import router as scan_tasks_router
from app.api.discovery import router as discovery_router
from app.api.inventory import router as inventory_router
from app.api.inventory_export import router as inventory_export_router
from app.api.report_builder import router as report_builder_router
from app.api.software_registry import exports as software_registry_exports, router as software_registry_router
from app.api.dashboard import router as dashboard_router
from app.api.audit import router as audit_router
from app.api.workers import router as workers_router
from app.core.config import settings
from app.core.logging import RequestLoggingMiddleware, configure_logging, event
from app.db.database import engine, scan_lock_engine
from app.scheduler.scheduler import start_scheduler, stop_scheduler
from app.services.cve_delivery import delivery_worker
from app.services.report_jobs import report_worker
from app.services.scan_queue import recover_abandoned_scans, scan_worker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    stopping = asyncio.Event()
    try:
        start_scheduler()
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(delivery_worker(stopping), name="cve-delivery")
            tasks.create_task(report_worker(stopping), name="report-worker")
            tasks.create_task(recover_abandoned_scans(stopping), name="scan-recovery")
            for index in range(settings.max_concurrent_scans):
                tasks.create_task(scan_worker(stopping), name=f"scan-worker-{index}")
            try:
                yield
            finally:
                stopping.set()
                stop_scheduler()
    finally:
        await scan_lock_engine.dispose()
        await engine.dispose()


# Создание FastAPI приложения
app = FastAPI(
    title="Independent Credentialed Asset Inventory Scanner",
    version="1.0.0",
    description="Collect asset inventory from Linux over SSH and Windows over WinRM.",
    lifespan=lifespan,
)

app.add_middleware(RequestLoggingMiddleware)

# Регистрация маршрутов
routers = [
    auth_router,
    access_router,
    assets_router,
    automation_scripts_router,
    credentials_router,
    scans_router,
    scan_tasks_router,
    discovery_router,
    inventory_router,
    inventory_export_router,
    software_registry_router,
    software_registry_exports,
    report_builder_router,
    dashboard_router,
    audit_router,
    workers_router,
]

for router in routers:
    app.include_router(router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith(("/api/v1/auth/", "/api/v1/credentials", "/api/v1/access/users")):
        errors = [{key: entry[key] for key in ("loc", "msg", "type")} for entry in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})
    return await request_validation_exception_handler(request, exc)


@app.get("/health", tags=["Health"])
async def health() -> Dict[str, str]:
    """Check whether the API process is running."""
    return {"status": "ok"}


@app.get("/ready", tags=["Health"])
async def ready() -> Dict[str, str]:
    """Check whether the API can connect to PostgreSQL."""
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")
        return {"status": "ready"}
    except Exception:
        event(logger, logging.ERROR, "DATABASE_OPERATION_FAILED", "Database readiness check failed", exc_info=True)
        raise
