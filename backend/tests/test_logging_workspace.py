import asyncio
import json
import logging
from datetime import timedelta
from io import BytesIO

from alembic import command
from alembic.config import Config
from docx import Document
from openpyxl import load_workbook
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import JsonFormatter, bind_context, sanitize
from app.db.models import AuditEvent, Scan, UserAccount, utcnow
from app.services import scan_queue as queue
from app.services.audit import audit
from app.services.log_retention import prune_logs
from app.services.scan_diagnostics import stage_event
from test_inventory_export import client, requires_postgres
from test_report_builder import report_account
from test_scan_queue_postgres import BACKEND, add_asset, postgres


def test_exception_frames_and_secret_fields_are_safe():
    assert sanitize({"status": "FAILED", "nested": {"refresh_token": "SECRET", "value": "password=PRIVATE"}}) == {
        "status": "FAILED", "nested": {"value": "password=[REDACTED]"},
    }
    logger = logging.Logger("app.test")
    stream = logging.StreamHandler(BytesIO())
    # Format a real exception record without printing the synthetic data.
    record = None

    def capture(item):
        nonlocal record
        record = item

    stream.emit = capture
    logger.addHandler(stream)
    with bind_context(scan_id=7, correlation_id="a" * 32):
        try:
            raise RuntimeError("BE-NEVER-LOGGED mongodb://myuser:private@example.test/db")
        except RuntimeError:
            logger.exception("Credential check", extra={"outcome": "failure"})
        event = json.loads(JsonFormatter().format(record))
    assert event["scan_id"] == 7 and event["correlation_id"] == "a" * 32
    assert event["exception_type"] == "RuntimeError" and event["stack_trace"][0]["function"]
    assert "private" not in repr(event) and "BE-NEVER-LOGGED" not in repr(event)


@requires_postgres
async def test_audit_search_pagination_permissions_and_reports(client, postgres):
    async with postgres[0].begin() as db:
        with bind_context(request_id="b" * 32, correlation_id="c" * 32, source_ip="203.0.113.11"):
            for name in ("Asset east", "Asset west", "Asset south"):
                await audit(db, "asset.created", "asset", resource_name=name, actor_id=17, actor_name="reviewer",
                            details={"access_token": "DO-NOT-STORE"})
    response = await client.get("/api/v1/audit/events", params={
        "actor": "review", "source_ip": "203.0.113.11", "event_code": "ASSET_CREATED", "limit": 1, "offset": 1,
    })
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 3 and page["items"][0]["resource_name"] == "Asset west"
    assert page["items"][0]["request_id"] == "b" * 32
    assert "DO-NOT-STORE" not in response.text
    scope = {
        "data_source": "audit_log", "layout": "detail", "audit_query": {"resource_type": "asset", "actor": "reviewer"},
        "columns": [{"field": "audit.resource_name"}, {"field": "audit.event_code"}],
    }
    report = "/api/v1/exports/reports"
    preview = await client.post(report + "/preview?limit=1", json=scope)
    assert preview.status_code == 200, preview.text
    assert preview.json()["statistics"]["rows"] == 3
    for fmt in ("xlsx", "docx", "pdf"):
        document = await client.post(report + "/download", json={**scope, "format": fmt})
        assert document.status_code == 200, document.text
        if fmt == "xlsx":
            assert list(load_workbook(BytesIO(document.content))["Report"].values)[1:] == [
                ("Asset south", "ASSET_CREATED"), ("Asset west", "ASSET_CREATED"), ("Asset east", "ASSET_CREATED"),
            ]
        elif fmt == "docx":
            assert len(Document(BytesIO(document.content)).tables[-1].rows) == 4
        else:
            assert document.content.startswith(b"%PDF")
    viewer = await report_account(postgres[0], "no-audit", ["inventory:read", "exports:read"])
    async with viewer:
        assert (await viewer.get("/api/v1/audit/events")).status_code == 403
        assert (await viewer.post(report + "/preview", json=scope)).status_code == 403
        assert (await viewer.post(report + "/exports", json=scope)).status_code == 403
        assert (await viewer.post(report + "/download", json=scope)).status_code == 403


@requires_postgres
async def test_audit_identifies_session_users_and_restores_known_historical_actors(client, postgres):
    sessions = postgres[0]
    operator = await report_account(sessions, "operator", ["access:manage"])

    def restore_actors(connection):
        config = Config(str(BACKEND / "alembic.ini"))
        config.attributes["connection"] = connection
        command.downgrade(config, "0019_logging_context")
        command.upgrade(config, "head")

    async with sessions.begin() as db:
        user = await db.scalar(select(UserAccount).where(UserAccount.username == "operator"))
        db.add_all([
            AuditEvent(action="user.signed_in", resource_type="user", resource_id=str(user.id)),
            AuditEvent(action="user.approved", resource_type="user", resource_id=str(user.id),
                       details={"actor": "previous-admin"}),
            AuditEvent(action="asset.deleted", resource_type="asset", resource_id="1"),
        ])
        await db.flush()
        connection = await db.connection()
        await connection.run_sync(restore_actors)

    async with operator:
        response = await operator.post("/api/v1/access/roles", json={"name": "New role", "permissions": []})
        assert response.status_code == 201, response.text

    result = await client.get("/api/v1/audit/events", params={"actor": "operator", "actor_type": "user"})
    assert result.status_code == 200, result.text
    assert [(row["action"], row["actor_name"], row["actor_id"]) for row in result.json()["items"]] == [
        ("role.created", "operator", user.id), ("user.signed_in", "operator", user.id),
    ]
    result = await client.get("/api/v1/audit/events", params={"actor": "previous-admin"})
    assert [(row["action"], row["actor_type"]) for row in result.json()["items"]] == [("user.approved", "user")]
    result = await client.get("/api/v1/audit/events", params={"actor_type": "unknown"})
    assert [(row["action"], row["actor_name"]) for row in result.json()["items"]] == [("asset.deleted", None)]


@requires_postgres
async def test_scan_diagnostics_correlation_and_retention(client, postgres, monkeypatch):
    correlation = "e" * 32
    asset_id = await add_asset(postgres[0])

    async def collect(scan_id, asset_id, started):
        from app.core.logging import context

        assert context()["correlation_id"] == correlation
        assert context()["scan_id"] == scan_id
        return queue.ScanResult(
            "AUTH_FAILED", "synthetic-super-secret-token", stage_events=[
                stage_event("authentication", "AUTH_FAILED", duration_ms=21),
            ],
        )

    monkeypatch.setattr(queue, "collect_scan", collect)
    with bind_context(correlation_id=correlation):
        scan_id = await queue.create_scan(asset_id)
    assert await queue.process_next_scan(asyncio.Event())
    txt = await client.get("/api/v1/scans/log.txt")
    assert txt.status_code == 200 and correlation in txt.text
    assert "AUTHENTICATION_FAILED" in txt.text and "synthetic-super-secret-token" not in txt.text
    async with postgres[0].begin() as db:
        scan = await db.get(Scan, scan_id)
        assert scan.attempt == 1 and scan.stage_events[-1]["scan_id"] == scan_id
        assert scan.stage_events[-2]["stage"] == "database_persistence"
        scan.finished_at = utcnow() - timedelta(days=100)
        event_id = await db.scalar(select(AuditEvent.id).where(AuditEvent.action == "scan.created"))
        event = await db.get(AuditEvent, event_id)
        event.occurred_at = utcnow() - timedelta(days=366)
    monkeypatch.setattr(settings, "audit_retention_days", 365)
    monkeypatch.setattr(settings, "scan_diagnostics_retention_days", 90)
    async with postgres[0].begin() as db:
        await prune_logs(db)
    async with postgres[0]() as db:
        scan = await db.get(Scan, scan_id)
        assert scan.status == "AUTH_FAILED" and scan.stage_events == []
        assert await db.get(AuditEvent, event_id) is None


@requires_postgres
async def test_failed_authentication_and_health_request_records(client, postgres, caplog):
    with caplog.at_level(logging.INFO, logger="app.api.http"):
        response = await client.post("/api/v1/auth/login", json={
            "username": "fake-user", "password": "discard-me-2026",
        })
        await client.get("/health")
    assert response.status_code == 401
    assert len(caplog.records) == 1
    record = json.loads(JsonFormatter().format(caplog.records[0]))
    assert record["http_route"] == "/api/v1/auth/login" and record["http_status"] == 401
    async with postgres[0]() as db:
        event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "user.sign_in_failed"))
        assert event.request_id == response.headers["x-request-id"]
        assert event.outcome == "failure"
        assert event.actor_type == "unknown" and event.actor_name is None
    assert "discard-me-2026" not in repr(record)


@requires_postgres
async def test_task_run_cancellation_is_audited(client, postgres):
    from app.db.models import ScanTask, ScanTaskRun, ScanTaskTarget

    asset_id = await add_asset(postgres[0])
    scan_id = await queue.create_scan(asset_id)
    async with postgres[0].begin() as db:
        task = ScanTask(name="Cancellation test", configuration={})
        db.add(task)
        await db.flush()
        run = ScanTaskRun(task_id=task.id, name=task.name, configuration={}, correlation_id="f" * 32)
        db.add(run)
        await db.flush()
        db.add(ScanTaskTarget(run_id=run.id, ip_address="192.0.2.1", scan_id=scan_id, status="QUEUED"))
    response = await client.post(f"/api/v1/scan-tasks/{task.id}/runs/{run.id}/cancel")
    assert response.status_code == 204, response.text
    async with postgres[0]() as db:
        scan = await db.get(Scan, scan_id)
        event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "scan_task.cancelled"))
        assert scan.status == "CANCELLED" and scan.finished_at
        assert event.correlation_id == "f" * 32 and event.details["count"] == 1
