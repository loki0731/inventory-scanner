"""Run with TEST_DATABASE_URL pointing to a PostgreSQL test database."""

import asyncio
import os
from pathlib import Path
import sys
from threading import Event
from uuid import uuid4

from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import assets, scans
from app.connections.winrm import WinRMConnection
from app.core.config import settings
from app.db.models import Asset, InventorySnapshot, Scan
from app.main import app
from app.services import scan_queue as queue

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is required",
)
BACKEND = Path(__file__).resolve().parents[1]


def migrate(connection):
    config = Config(str(BACKEND / "alembic.ini"))
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


@pytest.fixture
async def postgres(monkeypatch):
    url = os.environ["TEST_DATABASE_URL"]
    schema = f"scan_test_{uuid4().hex}"
    admin = create_async_engine(url)
    options = {"server_settings": {"search_path": schema}}
    database = create_async_engine(url, connect_args=options)
    locks = create_async_engine(url, connect_args=options)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        async with database.begin() as conn:
            await conn.run_sync(migrate)
        sessions = async_sessionmaker(database, expire_on_commit=False)
        monkeypatch.setattr(queue, "SessionLocal", sessions)
        monkeypatch.setattr(queue, "scan_lock_engine", locks)
        monkeypatch.setattr(queue, "_POLL_INTERVAL", 0.02)
        yield sessions, locks, schema
    finally:
        await locks.dispose()
        await database.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def add_asset(sessions):
    async with sessions.begin() as db:
        asset = Asset(hostname="inventory-test", ip_address="192.0.2.1", platform="windows")
        db.add(asset)
        await db.flush()
        return asset.id


async def read_scan(sessions, scan_id):
    async with sessions() as db:
        return await db.get(Scan, scan_id)


async def test_concurrent_submission_and_workers(postgres, monkeypatch):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def collect(scan_id, *_):
        calls.append(scan_id)
        started.set()
        await release.wait()
        return queue.ScanResult("SUCCESS", payload={"software": []})

    monkeypatch.setattr(queue, "collect_scan", collect)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"},
    ) as client:
        responses = await asyncio.gather(*(
            client.post(f"/api/v1/assets/{asset_id}/scan") for _ in range(8)
        ))
    assert sorted(response.status_code for response in responses) == [202] + [409] * 7
    scan_id = next(response.json()["scan_id"] for response in responses if response.status_code == 202)

    workers = [asyncio.create_task(queue.process_next_scan(asyncio.Event())) for _ in range(4)]
    try:
        await asyncio.wait_for(started.wait(), 3)
        with pytest.raises(queue.ActiveScanError):
            await queue.create_scan(asset_id)
        await queue.recover_scans()
        assert (await read_scan(sessions, scan_id)).status == "RUNNING"
    finally:
        release.set()
        results = await asyncio.wait_for(asyncio.gather(*workers), 5)

    assert results.count(True) == 1
    assert calls == [scan_id]
    assert (await read_scan(sessions, scan_id)).status == "SUCCESS"
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(InventorySnapshot)) == 1


async def test_claim_skips_a_row_locked_by_another_transaction(postgres):
    sessions, locks, _ = postgres
    first = await queue.create_scan(await add_asset(sessions))
    second = await queue.create_scan(await add_asset(sessions))

    async with sessions.begin() as db:
        await db.get(Scan, first, with_for_update=True)
        async with locks.begin() as lock:
            claim = await asyncio.wait_for(queue.claim_scan(lock), 3)
            assert claim.id == second
    assert (await read_scan(sessions, first)).status == "QUEUED"


async def test_cancel_queued_scan(postgres):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    scan_id = (await assets.manual_scan(asset_id)).scan_id
    cancelled = await scans.cancel(scan_id)
    assert cancelled.status == "CANCELLED"
    assert cancelled.started_at is None
    assert cancelled.finished_at is not None
    assert not await queue.process_next_scan(asyncio.Event())
    assert await queue.create_scan(asset_id) != scan_id


@pytest.mark.parametrize("terminal", ["CANCELLED", "TIMEOUT"])
async def test_drains_winrm_before_releasing_claim(postgres, monkeypatch, terminal):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    scan_id = await queue.create_scan(asset_id)
    started, closing = asyncio.Event(), asyncio.Event()
    release, operation_done, closed = Event(), Event(), Event()
    loop = asyncio.get_running_loop()
    conn = WinRMConnection("192.0.2.1", 5985, "test-user", "test-secret", timeout=10)
    conn.runspace = object()
    conn._connected = True

    def run_sync(_command):
        loop.call_soon_threadsafe(started.set)
        if not release.wait(10):
            raise RuntimeError("test did not release WinRM")
        operation_done.set()
        return "finished"

    def close_sync():
        if operation_done.is_set():
            closed.set()

    async def collect(*_):
        try:
            await conn.run("inventory")
            return queue.ScanResult("SUCCESS")
        finally:
            closing.set()
            await conn.close()

    monkeypatch.setattr(conn, "_run_sync", run_sync)
    monkeypatch.setattr(conn, "_close_sync", close_sync)
    monkeypatch.setattr(queue, "collect_scan", collect)
    monkeypatch.setattr(settings, "scan_timeout", 0.5 if terminal == "TIMEOUT" else 10)

    worker = asyncio.create_task(queue.process_next_scan(asyncio.Event()))
    try:
        await asyncio.wait_for(started.wait(), 3)
        if terminal == "CANCELLED":
            assert (await scans.cancel(scan_id)).status == "RUNNING"
        await asyncio.wait_for(closing.wait(), 3)
        await queue.recover_scans()
        assert (await read_scan(sessions, scan_id)).status == "RUNNING"
        assert not closed.is_set()
        with pytest.raises(queue.ActiveScanError):
            await queue.create_scan(asset_id)
    finally:
        release.set()
        await asyncio.wait_for(worker, 5)

    scan = await read_scan(sessions, scan_id)
    assert scan.status == terminal
    assert scan.finished_at is not None
    assert closed.is_set()
    assert await queue.create_scan(asset_id) != scan_id


async def test_recovers_after_worker_process_exits(postgres, monkeypatch):
    sessions, _, schema = postgres
    restart_id = await queue.create_scan(await add_asset(sessions))
    cancel_id = await queue.create_scan(await add_asset(sessions))
    script = """
import asyncio
import os
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.services import scan_queue as queue

async def crash():
    db = create_async_engine(
        os.environ["TEST_DATABASE_URL"],
        connect_args={"server_settings": {"search_path": os.environ["TEST_SCAN_SCHEMA"]}},
    )
    queue.SessionLocal = async_sessionmaker(db, expire_on_commit=False)
    async with db.begin() as first, db.begin() as second:
        assert await queue.claim_scan(first) is not None
        scan = await queue.claim_scan(second)
        assert scan is not None
        await queue.cancel_scan(scan.id)
        os._exit(0)

asyncio.run(crash())
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", script, cwd=BACKEND,
        env={**os.environ, "TEST_SCAN_SCHEMA": schema},
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, errors = await asyncio.wait_for(process.communicate(), 10)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode == 0, errors.decode()
    assert (await read_scan(sessions, restart_id)).status == "RUNNING"
    assert (await read_scan(sessions, cancel_id)).status == "RUNNING"

    async with asyncio.timeout(3):
        while True:
            await queue.recover_scans()
            recovered = await read_scan(sessions, restart_id)
            cancelled = await read_scan(sessions, cancel_id)
            if recovered.status == "QUEUED" and cancelled.status == "CANCELLED":
                break
            await asyncio.sleep(0.02)

    assert recovered.started_at is None
    assert cancelled.finished_at is not None

    async def collect(scan_id, *_):
        assert scan_id == restart_id
        return queue.ScanResult("SUCCESS")

    monkeypatch.setattr(queue, "collect_scan", collect)
    assert await queue.process_next_scan(asyncio.Event())
    assert (await read_scan(sessions, restart_id)).status == "SUCCESS"


async def test_persistence_failure_rolls_back_snapshot_and_finishes_job(postgres, monkeypatch):
    sessions, _, _ = postgres
    scan_id = await queue.create_scan(await add_asset(sessions))
    persist = queue.save_inventory

    async def collect(*_):
        return queue.ScanResult("SUCCESS", payload={"software": []})

    async def fail_after_writing(db, scan, asset, payload):
        await persist(db, scan, asset, payload)
        await db.flush()
        raise RuntimeError("simulated persistence failure")

    monkeypatch.setattr(queue, "collect_scan", collect)
    monkeypatch.setattr(queue, "save_inventory", fail_after_writing)
    assert await queue.process_next_scan(asyncio.Event())
    assert (await read_scan(sessions, scan_id)).status == "FAILED"
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(InventorySnapshot)) == 0


async def test_lifespan_runs_queued_job_and_drains_worker_on_shutdown(postgres, monkeypatch):
    sessions, _, _ = postgres
    scan_id = await queue.create_scan(await add_asset(sessions))
    started, cleaned_up = asyncio.Event(), asyncio.Event()

    async def collect(*_):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cleaned_up.set()

    monkeypatch.setattr(queue, "collect_scan", collect)
    monkeypatch.setattr(settings, "max_concurrent_scans", 1)
    async with asyncio.timeout(5):
        async with app.router.lifespan_context(app):
            await started.wait()
            assert (await read_scan(sessions, scan_id)).status == "RUNNING"

    assert cleaned_up.is_set()
    requeued = await read_scan(sessions, scan_id)
    assert requeued.status == "QUEUED"
    assert requeued.started_at is None


async def test_migration_handles_legacy_duplicates(postgres):
    sessions, locks, _ = postgres
    asset_id = await add_asset(sessions)

    def downgrade(connection):
        config = Config(str(BACKEND / "alembic.ini"))
        config.attributes["connection"] = connection
        command.downgrade(config, "0005_schema_v2")

    async with locks.begin() as conn:
        await conn.run_sync(downgrade)
        await conn.execute(
            text("INSERT INTO scans (asset_id, status) VALUES (:asset_id, 'QUEUED'), "
                 "(:asset_id, 'RUNNING'), (:asset_id, 'QUEUED')"),
            {"asset_id": asset_id},
        )
        await conn.run_sync(migrate)

    async with sessions() as db:
        jobs = (await db.scalars(select(Scan).order_by(Scan.id))).all()
        assert [job.status for job in jobs] == ["FAILED", "RUNNING", "FAILED"]
        assert all(job.finished_at for job in jobs if job.status == "FAILED")
    await queue.recover_scans()
    assert (await read_scan(sessions, jobs[1].id)).status == "QUEUED"


@pytest.fixture
def all_discovery_targets_up(monkeypatch):
    from app.services import target_discovery

    async def nmap_fixture(addresses, ipv6):
        raise AssertionError("an unauthenticated discovery process must not run")

    monkeypatch.setattr(target_discovery, "nmap_live_addresses", nmap_fixture)


async def test_bulk_scan_reuses_targets_and_searches_project_labels(postgres, monkeypatch, all_discovery_targets_up):
    from app.db.models import Credential
    from app.schemas import BulkScanCreate

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        credential = Credential(name="bulk-test", type="winrm_password",
                                username="test", encrypted_secret="unused")
        db.add(credential)
        await db.flush()
        credential_id = credential.id

    request = BulkScanCreate(
        targets="192.0.2.0/30 192.0.2.2", platform="windows", credential_id=credential_id,
        projects=["Проект А"], tags=["edge%server"],
    )
    async with sessions() as db:
        result = await assets.bulk_scan(request, db)
        assert [row["ip_address"] for row in result["queued"]] == ["192.0.2.1", "192.0.2.2"]
        assert not result["skipped"]

    async with sessions() as db:
        repeated = await assets.bulk_scan(request, db)
        assert not repeated["queued"]
        assert len(repeated["skipped"]) == 2

        listing = await scans.scans(limit=25, offset=0, db=db)
        assert [item.target_ip for item in listing.items] == ["192.0.2.2", "192.0.2.1"]
        assert all(item.status == "QUEUED" for item in listing.items)
        assert not (await assets.list_assets(limit=100, offset=0, db=db)).items
        assert (await assets.list_projects(db))["items"] == [{"name": "Проект А", "count": 0}]

    success_id, failure_id = (row["asset_id"] for row in result["queued"])

    async def collect(scan_id, asset_id, started):
        if asset_id == success_id:
            return queue.ScanResult("PARTIAL_SUCCESS", payload={
                "asset": {"hostname": "WIN01"}, "software": [],
            })
        assert asset_id == failure_id
        return queue.ScanResult("TIMEOUT", "WinRM connection timed out")

    monkeypatch.setattr(queue, "collect_scan", collect)
    assert await queue.process_next_scan(asyncio.Event())
    assert await queue.process_next_scan(asyncio.Event())
    async with sessions() as db:
        for value in ("проект", "192.0.2", "edge%server"):
            listing = await assets.list_assets(limit=1, offset=0, q=value, db=db)
            assert listing.total == 1
            assert listing.items[0].hostname == "WIN01"
        assert (await assets.list_assets(limit=100, offset=0, q="edge_server", db=db)).total == 0
        projects = await assets.list_projects(db)
        assert projects == {"items": [{"name": "Проект А", "count": 1}], "unassigned": 0}
        first = await assets.list_assets(limit=1, offset=0, project="Проект А", db=db)
        assert first.total == 1 and first.items[0].ip_address == "192.0.2.1"
        assert not (await assets.list_assets(limit=100, offset=0, project="", db=db)).items

        listing = await scans.scans(limit=25, offset=0, db=db)
        assert [(item.target_ip, item.status) for item in listing.items] == [
            ("192.0.2.2", "TIMEOUT"), ("192.0.2.1", "PARTIAL_SUCCESS"),
        ]
        assert listing.items[0].error == "COMMAND_TIMEOUT"


async def test_scheduled_scan_enqueues_once_and_saves_identity(postgres, monkeypatch):
    from datetime import datetime, timezone

    from app.scheduler import scheduler as scheduling
    from app.services.scan_service import save_inventory

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    slot = datetime(2026, 12, 11, 6, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(scheduling, "SessionLocal", sessions)
    monkeypatch.setattr(scheduling, "scheduled_slot", lambda schedule, now: slot)
    await scheduling.scheduled_scan_pass()
    async with sessions.begin() as db:
        assert await db.scalar(select(func.count()).select_from(Scan)) == 0
        asset = await db.get(Asset, asset_id)
        asset.schedule = {"weekday": 4, "time": "06:30", "timezone": "UTC"}

    await asyncio.gather(scheduling.scheduled_scan_pass(), scheduling.scheduled_scan_pass())
    async with sessions.begin() as db:
        scan = (await db.scalars(select(Scan).where(Scan.asset_id == asset_id))).one()
        asset = await db.get(Asset, asset_id)
        assert asset.last_scheduled_at == slot
        scan.status = "SUCCESS"
        scan.finished_at = slot
        await save_inventory(db, scan, asset, {
            "asset": {"hostname": "WIN01", "fqdn": "win01.example.test."},
            "software": [],
        })

    await scheduling.scheduled_scan_pass()
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Scan)) == 1
        output = await assets.get_asset(asset_id, db)
        assert output.hostname == "WIN01"
        assert output.fqdn == "win01.example.test"
        scheduled = await assets.list_assets(limit=25, offset=0, scheduled=True, db=db)
        assert [item.id for item in scheduled.items] == [asset_id]


async def test_named_scan_task_edit_rerun_and_report(postgres, monkeypatch, all_discovery_targets_up):
    from app.db.database import get_session
    from app.db.models import Credential

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        credential = Credential(name="task credential", type="winrm_password",
                                username="private-user", encrypted_secret="private-value")
        db.add(credential)
        db.add(Asset(hostname="linux-existing", ip_address="192.0.2.3", platform="linux"))
        await db.flush()
        credential_id = credential.id

    async def override_session():
        async with sessions() as db:
            yield db

    async def collect(scan_id, asset_id, started):
        async with sessions() as db:
            asset = await db.get(Asset, asset_id)
        if asset.ip_address == "192.0.2.2":
            return queue.ScanResult("TIMEOUT", "WinRM connection timed out")
        return queue.ScanResult("SUCCESS", collectors_ok=1, payload={
            "asset": {"hostname": "WIN01"},
            "software": [],
            "services": [{"name": "example"}],
            "coverage": {"services": {"collector": "windows.services", "status": "SUCCESS"}},
        })

    monkeypatch.setattr(queue, "collect_scan", collect)
    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    config = {
        "name": "Office inventory", "targets": "192.0.2.0/29 192.0.2.2",
        "platform": "windows", "credential_id": credential_id, "projects": ["Office"],
        "schedule": {"weekday": 2, "time": "03:30", "timezone": "Europe/Moscow"},
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}) as client:
        base = "/api/v1/scan-tasks"
        created = await client.post(base, json=config)
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["schedule"] == config["schedule"]
        first = task["latest_run"]
        task_path = f"{base}/{task['id']}"
        assert first["counts"] == {"QUEUED": 5, "SKIPPED": 1}
        assert (await client.post(f"{task_path}/runs")).status_code == 409

        edited = {**config, "name": "Office retry", "targets": "192.0.2.2"}
        assert (await client.put(task_path, json=edited)).status_code == 200
        await asyncio.gather(*(queue.process_next_scan(asyncio.Event()) for _ in range(5)))
        second = await client.post(f"{task_path}/runs")
        assert second.status_code == 202, second.text
        assert second.json()["targets"] == "192.0.2.2"
        assert await queue.process_next_scan(asyncio.Event())

        first_path = f"{task_path}/runs/{first['id']}"
        details = (await client.get(first_path)).json()
        assert details["name"] == "Office inventory"
        assert details["targets"] == config["targets"]
        assert details["counts"] == {"SUCCESS": 4, "TIMEOUT": 1, "SKIPPED": 1}
        assert [x["ip_address"] for x in details["targets_results"]] == [f"192.0.2.{i}" for i in range(1, 7)]
        report = await client.get(f"{first_path}/log.txt")
        assert report.status_code == 200
        assert 'attachment;' in report.headers["content-disposition"]
        assert "services: 1" in report.text
        assert "COMMAND_TIMEOUT" in report.text
        assert "TARGET_PLATFORM_MISMATCH" in report.text
        assert "private-user" not in report.text and "private-value" not in report.text
        collected = await client.get("/api/v1/scans", params={"status_group": "collected", "limit": 1})
        assert collected.json()["total"] == 4
        assert [row["status"] for row in collected.json()["items"]] == ["SUCCESS"]
        individual_log = await client.get("/api/v1/scans/log.txt")
        assert individual_log.status_code == 200
        assert "individual-scans.txt" in individual_log.headers["content-disposition"]
        assert "COMMAND_TIMEOUT" in individual_log.text
        assert (await client.get(task_path + "/runs")).json()["total"] == 2

        assert (await client.get(task_path + "/log.txt")).status_code == 404

        listing = (await client.get(base)).json()
        assert listing["items"][0]["latest_run"]["id"] == second.json()["id"]
        assert listing["items"][0]["latest_collected_run"]["id"] == first["id"]
        filtered_runs = (await client.get(task_path + "/runs", params={"status_group": "collected"})).json()
        assert filtered_runs["total"] == 1
        assert [run["id"] for run in filtered_runs["items"]] == [first["id"]]
        assert filtered_runs["task"]["schedule"] == config["schedule"]


async def test_platform_free_task_runs_mixed_cidr_and_single_ip(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import Credential
    from app.services import scan_service

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        ssh = Credential(name="SSH", type="ssh_password", username="scan", encrypted_secret="unused")
        winrm = Credential(name="WinRM", type="winrm_password", username="scan", encrypted_secret="unused")
        db.add_all([ssh, winrm, Asset(hostname="linux-existing", ip_address="192.0.2.0", platform="linux")])
        await db.flush()
        credential_ids = [ssh.id, winrm.id]

    calls = []

    async def collect(asset, scan_id, started, profile, paths, ids, credentials):
        calls.append((asset.ip_address, asset.platform, ids))
        if asset.ip_address == "192.0.2.1" and asset.platform == "linux":
            return queue.ScanResult("UNREACHABLE")
        return queue.ScanResult("SUCCESS", credential_attempts=[{
            "credential_id": ids[0], "hostname": "inventory-host",
        }])

    async def override_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    monkeypatch.setattr(scan_service, "SessionLocal", sessions)
    monkeypatch.setattr(scan_service, "collect_for_target", collect)

    schedule = {"weekday": 2, "time": "03:30", "timezone": "UTC"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"},
    ) as client:
        base = "/api/v1/scan-tasks"
        response = await client.post(base, json={
            "name": "Mixed network", "targets": "192.0.2.0/31", "credential_ids": credential_ids,
            "profile": "discovery", "schedule": schedule,
        })
        assert response.status_code == 201, response.text
        task = response.json()
        assert task["platform"] is None
        assert task["schedule"] == schedule
        assert task["latest_run"]["counts"] == {"QUEUED": 2}

        for _ in range(2):
            assert await queue.process_next_scan(asyncio.Event())
        assert calls == [
            ("192.0.2.0", "linux", credential_ids[:1]),
            ("192.0.2.1", "linux", credential_ids[:1]),
            ("192.0.2.1", "windows", credential_ids[1:]),
        ]

        response = await client.post(base, json={
            "name": "One address", "targets": "192.0.2.1", "credential_ids": credential_ids,
            "profile": "discovery",
        })
        assert response.status_code == 201, response.text
        assert response.json()["latest_run"]["counts"] == {"QUEUED": 1}
        assert await queue.process_next_scan(asyncio.Event())
        assert len(calls) == 4
        assert calls[-1] == ("192.0.2.1", "windows", credential_ids[1:])

    async with sessions() as db:
        windows = await db.scalar(select(Asset).where(Asset.ip_address == "192.0.2.1"))
        assert (windows.platform, windows.credential_id, windows.pending_discovery) == ("windows", credential_ids[1], False)


async def test_project_survives_member_move(postgres):
    from app.schemas import AssetUpdate, ProjectCreate

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    async with sessions() as db:
        await assets.create_project(ProjectCreate(name="Empty project"), db)
        assert (await assets.list_projects(db))["items"] == [{"name": "Empty project", "count": 0}]
        await assets.update_asset(asset_id, AssetUpdate(projects=["Old", "Shared"]), db)
        updated = await assets.update_asset(asset_id, AssetUpdate(projects=["New", "Shared"]), db)
        assert updated.projects == ["New", "Shared"]
        assert not (await assets.list_assets(limit=25, offset=0, project="Old", db=db)).items
        assert (await assets.list_assets(limit=25, offset=0, project="New", db=db)).items[0].id == asset_id
        assert (await assets.list_projects(db))["items"] == [
            {"name": "Empty project", "count": 0}, {"name": "New", "count": 1},
            {"name": "Old", "count": 0}, {"name": "Shared", "count": 1},
        ]


async def test_delete_credential_asset_and_task(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import Credential

    sessions, _, _ = postgres
    assigned_id = await add_asset(sessions)
    async with sessions.begin() as db:
        credential = Credential(name="to-delete", type="winrm_password",
                                username="test", encrypted_secret="unused")
        db.add(credential)
        db.add(Asset(hostname="another-host", ip_address="192.0.2.2", platform="windows"))
        await db.flush()
        credential_id = credential.id
        (await db.get(Asset, assigned_id)).credential_id = credential_id

    async def override_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}) as client:
        credential_path = f"/api/v1/credentials/{credential_id}"
        created = await client.post("/api/v1/scan-tasks", json={
            "name": "Task to delete", "targets": "192.0.2.2", "platform": "windows",
            "credential_id": credential_id, "projects": ["Original / East"],
        })
        assert created.status_code == 201, created.text
        task_path = f"/api/v1/scan-tasks/{created.json()['id']}"

        async with sessions() as db:
            target_id = await db.scalar(select(Asset.id).where(Asset.ip_address == "192.0.2.2"))
        asset_path = f"/api/v1/assets/{target_id}"
        projects_path = "/api/v1/assets/projects"
        assert (await client.put(projects_path, params={"name": "Original / East"},
                                 json={"name": "Renamed"})).status_code == 200
        assert (await client.get(asset_path)).json()["projects"] == ["Renamed"]
        assert (await client.get(task_path + "/runs")).json()["task"]["projects"] == ["Renamed"]
        assert (await client.delete(projects_path, params={"name": "Renamed"})).status_code == 204
        assert (await client.get(asset_path)).json()["projects"] == []
        assert (await client.get(task_path + "/runs")).json()["task"]["projects"] == []

        assert (await client.delete(credential_path)).status_code == 204
        assert (await client.get(f"/api/v1/assets/{assigned_id}")).json()["credential_id"] is None
        task = (await client.get(task_path + "/runs")).json()
        assert task["task"]["credential_id"] is None
        assert task["items"][0]["credential_id"] is None
        rerun = await client.post(task_path + "/runs")
        assert rerun.status_code == 400
        assert "replacement" in rerun.json()["detail"]

        assert (await client.delete(task_path)).status_code == 204
        assert (await client.get(task_path + "/runs")).status_code == 404
        assert (await client.get(asset_path)).status_code == 200
        listing = (await client.get("/api/v1/scans", params={"asset_id": target_id})).json()
        assert listing["items"][0]["status"] == "CANCELLED"

        replacement = await client.post("/api/v1/credentials", json={
            "name": "Still exists", "type": "winrm_password", "username": "test", "secret": "unused",
        })
        assert replacement.status_code == 201, replacement.text
        replacement_id = replacement.json()["id"]
        new_task = await client.post("/api/v1/scan-tasks", json={
            "name": "Independent deletion", "targets": "192.0.2.2", "platform": "windows",
            "credential_id": replacement_id, "projects": ["Keep project"],
        })
        new_path = f"/api/v1/scan-tasks/{new_task.json()['id']}"
        assert (await client.delete(asset_path)).status_code == 204
        assert (await client.get(asset_path)).status_code == 404
        assert {"name": "Keep project", "count": 0} in (await client.get(projects_path)).json()["items"]
        assert (await client.delete(new_path)).status_code == 204
        assert any(row["id"] == replacement_id for row in (await client.get("/api/v1/credentials")).json()["items"])


async def test_multiple_credentials_collect_once_per_host_and_merge(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import Credential
    from app.domain.inventory import RawInventory, SoftwareItem
    from app.services import scan_service

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        credentials = [
            Credential(name=f"Inventory {i}", type="winrm_password", username="test", encrypted_secret="unused")
            for i in range(3)
        ]
        db.add_all(credentials)
        await db.flush()
        ids = [row.id for row in credentials]

    async def override_session():
        async with sessions() as db:
            yield db

    calls = []

    async def collect(asset, credential_id, scan_id):
        calls.append((asset.ip_address, credential_id))
        if credential_id == ids[2]:
            return scan_service.CredentialInventory("AUTH_FAILED", error="Access denied")
        raw = RawInventory()
        raw.system.hostname = "host-" + asset.ip_address.split(".")[-1]
        raw.system.platform = "windows"
        shared = SoftwareItem("Shared tool", "unknown" if credential_id == ids[0] else "2.0",
                              source="registry", ecosystem="windows")
        raw.software.append(shared)
        if credential_id == ids[1]:
            raw.software.extend([
                SoftwareItem("Shared tool", "2.0", source="msi", ecosystem="windows"),
                SoftwareItem("Additional tool", "1.0", source="msi", ecosystem="windows"),
            ])
        return scan_service.CredentialInventory("SUCCESS", raw, collectors_ok=1)

    monkeypatch.setattr(scan_service, "SessionLocal", sessions)
    monkeypatch.setattr(scan_service, "collect_with_credential", collect)
    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}) as client:
        response = await client.post("/api/v1/scan-tasks", json={
            "name": "Multi-credential task", "targets": "192.0.2.1 192.0.2.2",
            "platform": "windows", "credential_ids": [*ids, ids[0]],
        })
        assert response.status_code == 201, response.text
        task = response.json()
        assert task["credential_ids"] == ids
        assert task["latest_run"]["counts"] == {"QUEUED": 2}
        assert await queue.process_next_scan(asyncio.Event())
        assert await queue.process_next_scan(asyncio.Event())
        assert calls == [(address, key) for address in ("192.0.2.1", "192.0.2.2") for key in ids]

        path = f"/api/v1/scan-tasks/{task['id']}/runs/{task['latest_run']['id']}"
        run = (await client.get(path)).json()
        assert run["counts"] == {"PARTIAL_SUCCESS": 2}
        for target in run["targets_results"]:
            assert target["result"]["software_count"] == 2
            assert [attempt["status"] for attempt in target["result"]["credential_attempts"]] == [
                "SUCCESS", "SUCCESS", "AUTH_FAILED",
            ]
            async with sessions() as db:
                asset_id = await db.scalar(select(Asset.id).where(Asset.ip_address == target["ip_address"]))
            inventory = (await client.get(f"/api/v1/assets/{asset_id}/inventory")).json()
            shared = [item for item in inventory["software"] if item["name"] == "Shared tool"]
            assert len(shared) == 1
            assert shared[0]["version"] == "2.0"
            assert shared[0]["sources"] == ["msi", "registry"]
            assert {obs["evidence"]["credential_id"] for source in shared[0]["observations"]
                    for obs in source["observations"]} == set(ids[:2])
        log = (await client.get(path + "/log.txt")).text
        assert f"Credential #{ids[2]}: auth failed" in log
        assert "auth failed" in log
        assert (await client.delete(f"/api/v1/credentials/{ids[1]}")).status_code == 204
        assert (await client.get(path)).json()["credential_ids"] == [ids[0], ids[2]]


async def test_subnet_discovery_queues_only_live_and_explicit_targets(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import Credential
    from app.services import target_discovery

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        cred = Credential(name="Linux inventory", username="test", encrypted_secret="unused", type="ssh_password")
        db.add(cred)
        db.add(Asset(hostname="192.0.2.1", ip_address="192.0.2.1", platform="windows", pending_discovery=True))
        await db.flush()
        credential_id = cred.id

    async def override_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}) as client:
        created = await client.post("/api/v1/scan-tasks", json={
            "name": "Linux subnet discovery", "targets": "192.0.2.0/30 192.0.2.9",
            "platform": "linux", "credential_ids": [credential_id],
        })
        assert created.status_code == 201, created.text
        task = created.json()
        run = task["latest_run"]
        assert run["counts"] == {"QUEUED": 3}
        report = await client.get(f"/api/v1/scan-tasks/{task['id']}/runs/{run['id']}/log.txt")
        assert "192.0.2.2" in report.text
        async with sessions() as db:
            rows = (await db.scalars(select(Asset).order_by(Asset.ip_address))).all()
            assert [(row.ip_address, row.platform) for row in rows] == [
                ("192.0.2.1", "linux"), ("192.0.2.2", "linux"), ("192.0.2.9", "linux"),
            ]
            assert all(row.pending_discovery for row in rows)


async def test_credential_project_follows_rename_and_delete(postgres):
    from app.api import credentials
    from app.api.scan_tasks import TaskConfiguration
    from app.schemas import CredentialCreate, CredentialUpdate, ProjectCreate
    from pydantic import ValidationError

    sessions, _, _ = postgres
    async with sessions() as db:
        await assets.create_project(ProjectCreate(name="Inventory"), db)
        credential = await credentials.create_credential(CredentialCreate(
            name="SSH inventory", type="ssh_password", username="scan",
            secret="unused", project="Inventory",
        ), db)
        credential_id = credential.id
        assert credential.project == "Inventory"
        await assets.rename_project(ProjectCreate(name="Operations"), "Inventory", db)
        await db.refresh(credential)
        assert credential.project == "Operations"
        edited = await credentials.update_credential(credential_id, CredentialUpdate(project=None), db)
        assert edited.project is None
        await credentials.update_credential(credential_id, CredentialUpdate(project="Operations"), db)
        await assets.delete_project("Operations", db)
        await db.refresh(credential)
        assert credential.project is None

    with pytest.raises(ValidationError):
        TaskConfiguration(name="Too many projects", targets="192.0.2.1",
                          platform="linux", projects=["Inventory", "Operations"])


async def test_register_login_and_enforce_role_permissions(postgres, monkeypatch):
    from app.db.database import get_session

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)

    async def override_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    transport = ASGITransport(app=app)
    bearer = f"Bearer {settings.api_token.get_secret_value()}"
    async with (
        AsyncClient(transport=transport, base_url="http://test", headers={"Authorization": bearer}) as admin,
        AsyncClient(transport=transport, base_url="http://test") as browser,
    ):
        base = "/api/v1"
        auth = base + "/auth"
        access = base + "/access"
        password = "test password with spaces"
        login = {"username": "New.Operator", "password": password}
        assert (await browser.get(base + "/assets")).status_code == 401
        invalid = await browser.post(auth + "/register", json={**login, "password": "too-short", "password_confirmation": "too-short"})
        assert invalid.status_code == 422 and "too-short" not in invalid.text
        assert (await browser.post(auth + "/register", json={
            **login, "password_confirmation": "mismatch",
        })).status_code == 422
        assert (await browser.post(auth + "/register", json={**login, "password_confirmation": password})).status_code == 202
        assert (await browser.post(auth + "/login", json=login)).status_code == 403
        user = (await admin.get(access + "/users")).json()["items"][0]
        assert user["username"] == "new.operator" and not user["enabled"] and user["role_id"] is None
        assert user["approved_at"] is None
        assert password not in str(user) and "password_hash" not in user

        role = await admin.post(access + "/roles", json={"name": "Asset reader", "permissions": ["assets:read"]})
        assert role.status_code == 201, role.text
        role_id = role.json()["id"]
        assert (await admin.put(f"{access}/users/{user['id']}", json={
            "enabled": True, "role_id": role_id,
        })).status_code == 200
        result = await browser.post(auth + "/login", json=login)
        assert result.status_code == 204, result.text
        assert "HttpOnly" in result.headers["set-cookie"] and "SameSite=strict" in result.headers["set-cookie"]
        assert (await browser.get(auth + "/me")).json()["permissions"] == ["assets:read"]
        assert (await browser.get(base + "/assets")).status_code == 200
        assert (await browser.get(base + "/credentials")).status_code == 403
        assert (await browser.get(base + "/assets/projects")).status_code == 403
        assert (await browser.get(access + "/roles")).status_code == 403
        assert (await browser.post(base + "/exports/inventory/preview", json={},
                                   headers={"X-Inventory-Request": "1"})).status_code == 403

        target = f"{base}/assets/{asset_id}"
        write = {"description": "changed by account"}
        csrf = {"X-Inventory-Request": "1"}
        assert (await browser.put(target, json=write, headers=csrf)).status_code == 403
        assert (await admin.put(f"{access}/roles/{role_id}", json={
            "name": "Asset editor", "permissions": ["assets:manage"],
        })).status_code == 200
        assert (await browser.get(target)).status_code == 200
        assert (await browser.put(target, json=write)).status_code == 403
        assert (await browser.put(target, json=write, headers=csrf)).status_code == 200
        assert (await browser.put(target, json={"projects": ["New project"]}, headers=csrf)).status_code == 403
        assert (await browser.put(target, json={"enabled": True}, headers=csrf)).status_code == 403
        saved_cookie = browser.cookies.get("inventory_session")
        assert saved_cookie
        assert (await browser.post(auth + "/logout", headers=csrf)).status_code == 204
        browser.cookies.set("inventory_session", saved_cookie, path="/api/v1")
        assert (await browser.get(target)).status_code == 401
        browser.cookies.clear()
        assert (await browser.post(auth + "/login", json=login)).status_code == 204
        previous_session = browser.cookies.get("inventory_session")
        new_password = "new password with spaces"
        change = {"current_password": password, "password": new_password, "password_confirmation": new_password}
        assert (await browser.post(auth + "/password", json={**change, "password_confirmation": "mismatch"},
                                   headers=csrf)).status_code == 422
        assert (await browser.post(auth + "/password", json={**change, "current_password": "wrong"},
                                   headers=csrf)).status_code == 403
        assert (await browser.post(auth + "/password", json=change, headers=csrf)).status_code == 204
        assert browser.cookies.get("inventory_session") != previous_session
        async with AsyncClient(transport=transport, base_url="http://test") as other:
            other.cookies.set("inventory_session", previous_session, path="/api/v1")
            assert (await other.get(target)).status_code == 401
            other.cookies.clear()
            assert (await other.post(auth + "/login", json=login)).status_code == 401
            assert (await other.post(auth + "/login", json={**login, "password": new_password})).status_code == 204
        assert (await admin.put(f"{access}/users/{user['id']}", json={
            "enabled": False, "role_id": role_id,
        })).status_code == 200
        assert (await browser.get(target)).status_code == 401


async def test_administrator_setup_needs_no_token_and_is_atomic(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import UserAccount

    sessions, _, _ = postgres

    async def override_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, override_session)
    transport = ASGITransport(app=app)
    monkeypatch.setattr(settings, "api_token", None)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as first,
        AsyncClient(transport=transport, base_url="http://test") as second,
    ):
        setup = "/api/v1/auth/setup"
        assert (await first.get(setup)).json() == {"required": True, "api_token_enabled": False}
        password = "administrator password for test"
        assert (await first.get("/api/v1/auth/me", headers={"Authorization": "Bearer "})).status_code == 401
        assert (await first.post("/api/v1/auth/register", json={
            "username": "Administrator", "password": password, "password_confirmation": password,
        })).status_code == 422
        assert (await first.post(setup, json={"username": "other", "password": password, "password_confirmation": password})).status_code == 422

        assert (await first.post(setup, json={"password": password})).status_code == 422
        assert (await first.post(setup, json={"password": password, "password_confirmation": "mismatch"})).status_code == 422

        inputs = [(first, password), (second, password + " second")]
        responses = await asyncio.gather(*(
            client.post(setup, json={"password": candidate, "password_confirmation": candidate})
            for client, candidate in inputs
        ))
        assert sorted(response.status_code for response in responses) == [204, 409]
        winner_index = next(i for i, response in enumerate(responses) if response.status_code == 204)
        browser, winner_password = inputs[winner_index]
        assert "HttpOnly" in responses[winner_index].headers["set-cookie"]
        assert (await browser.get(setup)).json() == {"required": False, "api_token_enabled": False}
        identity = (await browser.get("/api/v1/auth/me")).json()
        assert identity["username"] == "administrator"
        assert "access:manage" in identity["permissions"]
        assert (await browser.get("/api/v1/access/users")).json()["total"] == 1
        async with sessions() as db:
            account = (await db.scalars(select(UserAccount))).one()
            assert account.password_hash.startswith("scrypt$")
            assert winner_password not in account.password_hash

        assert (await browser.post("/api/v1/auth/logout", headers={"X-Inventory-Request": "1"})).status_code == 204
        assert (await browser.post("/api/v1/auth/login", json={
            "username": "administrator", "password": winner_password,
        })).status_code == 204
        assert (await browser.post(setup, json={"password": password, "password_confirmation": password})).status_code == 409

        roles = (await browser.get("/api/v1/access/roles")).json()["items"]
        viewer = next(role for role in roles if role["name"] == "Viewer")
        headers = {"X-Inventory-Request": "1"}
        data = {"username": "inventory.reader", "password": "another user password",
                "enabled": True, "role_id": viewer["id"], "password_confirmation": "another user password"}
        create = "/api/v1/access/users"
        assert (await browser.post(create, json={**data, "username": "administrator"}, headers=headers)).status_code == 422
        created = await browser.post(create, json=data, headers=headers)
        assert created.status_code == 201, created.text
        assert created.json()["username"] == "inventory.reader"
        assert "password_hash" not in created.json()

        assert created.json()["approved_at"] is None and not created.json()["enabled"]
        reader = second if browser is first else first
        credentials = {"username": data["username"], "password": data["password"]}
        assert (await reader.post("/api/v1/auth/login", json=credentials)).status_code == 403
        assert (await reader.get("/api/v1/assets")).status_code == 401
        approved = await browser.put(f"{create}/{created.json()['id']}", headers=headers, json={
            "enabled": True, "role_id": viewer["id"],
        })
        assert approved.status_code == 200 and approved.json()["approved_at"]
        assert (await reader.post("/api/v1/auth/login", json=credentials)).status_code == 204
        assert (await reader.get("/api/v1/assets")).status_code == 200
        assert (await reader.get(create)).status_code == 403


async def test_segments_and_address_history_preserve_asset_identity(postgres, monkeypatch):
    from app.db.database import get_session
    from app.db.models import Credential

    sessions, _, _ = postgres
    async def session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, session)
    async with sessions.begin() as db:
        credential = Credential(name="segments-test", type="winrm_password", username="test", encrypted_secret="unused")
        db.add(credential)
        await db.flush()
        credential_id = credential.id
    auth = {"Authorization": f"Bearer {settings.api_token.get_secret_value()}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=auth) as client:
        for segment in ("office", "plant"):
            response = await client.post("/api/v1/assets/bulk-scan", json={
                "credential_id": credential_id, "segment": segment, "targets": "192.0.2.13", "platform": "windows",
            })
            assert response.status_code == 202, response.text
        async with sessions() as db:
            candidates = (await db.scalars(select(Asset).order_by(Asset.segment))).all()
            assert [(row.segment, row.ip_address) for row in candidates] == [
                ("office", "192.0.2.13"), ("plant", "192.0.2.13"),
            ]
            office = candidates[0]
        async with sessions.begin() as db:
            queued = await db.scalar(select(Scan).where(Scan.asset_id == office.id))
            queued.status = "CANCELLED"
        updated = await client.put(f"/api/v1/assets/{office.id}", json={"ip_address": "192.0.2.14"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["id"] == office.id
        assert updated.json()["address_history"][0]["ip_address"] == "192.0.2.13"


async def test_remote_worker_claim_and_repeat_result(postgres, monkeypatch):
    from pydantic import SecretStr
    from app.api import workers
    from app.core.logging import bind_context

    sessions, locks, _ = postgres
    monkeypatch.setattr(workers, "SessionLocal", sessions)
    monkeypatch.setattr(workers, "scan_lock_engine", locks)
    monkeypatch.setattr(settings, "remote_worker_tokens", {"plant": SecretStr("worker-credential")})
    asset_id = await add_asset(sessions)
    async with sessions.begin() as db:
        asset = await db.get(Asset, asset_id)
        asset.segment = "plant"
        with bind_context(correlation_id="a" * 32):
            scan_id = await queue.enqueue_scan(db, asset_id)
    async with locks.begin() as connection:
        assert await queue.claim_scan(connection) is None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test",
                           headers={"Authorization": "Bearer worker-credential"}) as client:
        assert (await client.post("/api/v1/workers/office/claim", json={"worker_id": "collector-1"})).status_code == 401
        base = "/api/v1/workers/plant"
        claimed = await client.post(base + "/claim", json={"worker_id": "collector-1"})
        assert claimed.status_code == 200, claimed.text
        job = claimed.json()
        assert job["scan_id"] == scan_id and job["correlation_id"] == "a" * 32 and job["attempt"] == 1
        body = {"status": "PARTIAL_SUCCESS", "payload": {"asset": {"hostname": "WIN01"}, "software": [], "coverage": {}}}
        body["stage_events"] = [{"stage": "software_collection", "status": "PARTIAL", "duration_ms": 19,
                                 "correlation_id": "forged-event", "stdout": "must-not-be-persisted"}]
        for _ in range(2):
            completed = await client.post(base + f"/{scan_id}/result", headers={"Worker-Claim": job["claim"]}, json=body)
            assert completed.status_code == 200, completed.text
            assert completed.json()["status"] == "PARTIAL_SUCCESS"
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(InventorySnapshot).where(InventorySnapshot.scan_id == scan_id)) == 1
        persisted = await db.get(Scan, scan_id)
        stage = next(item for item in persisted.stage_events if item["stage"] == "software_collection")
        assert stage["correlation_id"] == "a" * 32 and stage["reason_code"] == "PARTIAL_COLLECTION"
        assert "must-not-be-persisted" not in repr(persisted.stage_events)
    from datetime import timedelta
    from app.db.models import utcnow
    async with sessions.begin() as db:
        next_id = await queue.enqueue_scan(db, asset_id)
    async with locks.begin() as connection:
        next_job = await queue.claim_scan(connection, segment="plant", worker_id="collector-1")
        assert next_job.id == next_id
    async with sessions.begin() as db:
        stale_job = await db.get(Scan, next_id)
        stale_job.worker_expires_at = utcnow() - timedelta(seconds=1)
    await queue.recover_scans()
    failed = await read_scan(sessions, next_id)
    assert (failed.status, failed.error) == ("FAILED", "Segment worker lease expired")


async def test_cve_delivery_retry_keeps_identifier_and_body(postgres, monkeypatch):
    import httpx
    from app.db.models import SnapshotDelivery, utcnow
    from app.services import cve_delivery

    sessions, _, _ = postgres
    monkeypatch.setattr(cve_delivery, "SessionLocal", sessions)
    monkeypatch.setattr(settings, "cve_monitor_import_url", "https://monitor.test/api/v1/inventory/imports")
    asset_id = await add_asset(sessions)

    async def collect(*_):
        return queue.ScanResult("SUCCESS", payload={"asset": {"hostname": "WIN01"}, "software": [], "coverage": {}})

    monkeypatch.setattr(queue, "collect_scan", collect)
    await queue.create_scan(asset_id)
    assert await queue.process_next_scan(asyncio.Event())
    requests = []
    def monitor(request):
        requests.append(request.content)
        return httpx.Response(503) if len(requests) == 1 else httpx.Response(200, json={"new_snapshots": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(monitor)) as client:
        assert await cve_delivery.deliver_snapshot(client)
        async with sessions.begin() as db:
            item = await db.scalar(select(SnapshotDelivery))
            assert item.last_error == "HTTP 503"
            item.next_attempt_at = utcnow()
        assert await cve_delivery.deliver_snapshot(client)
        assert not await cve_delivery.deliver_snapshot(client)
    assert requests[0] == requests[1]
