"""Manual file export integration tests against PostgreSQL."""
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import update

from app.core.config import settings
from app.db.database import get_session
from app.db.models import Asset, Credential, Software
from app.domain.inventory import RawInventory, SoftwareItem
from app.main import app
from app.normalization.normalizer import normalize
from app.services import inventory_export as exporter, scan_queue as queue
from test_scan_queue_postgres import add_asset, postgres

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs/schemas/inventory-export-1.0.json"
EXAMPLE = SCHEMA_PATH.parents[1] / "examples/inventory-export-1.0.json"
BASE = "/api/v1/exports/inventory"
requires_postgres = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is required",
)


@pytest.fixture
async def client(postgres):
    sessions, _, _ = postgres

    async def session():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
            headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}"},
        ) as http:
            yield http
    finally:
        del app.dependency_overrides[get_session]


async def save_scan(monkeypatch, asset_id, *, version="1:3.1-2+deb12u1", partial=False):
    raw = RawInventory()
    raw.system.platform = "windows"
    raw.system.hostname = "server-fixture"
    raw.system.os_name = "Windows Server 2019"
    raw.system.os_version = "10.0.17763"
    raw.system.os_evidence = {"CurrentBuild": "17763", "UBR": 5936, "EditionID": "ServerDatacenter"}
    raw.software.append(SoftwareItem(
        "Криптография 🛡", version, source="dpkg", architecture="amd64",
        evidence={"epoch": "1", "release": "2+deb12u1", "version": "3.1",
                  "raw_record": {"secret": "INJECTED_COLLECTOR_SECRET"}},
    ))
    raw.updates.append({"kb": "KB5039217", "evidence": {"source": "Get-HotFix"}})
    raw.features.append({"name": "Web-Server", "state": "Installed", "type": "Role"})
    raw.coverage["dpkg"] = {"collector": "linux.dpkg", "status": "SUCCESS"}
    if partial:
        raw.coverage["msi"] = {"collector": "windows.msi", "status": "FAILED"}
        raw.collector_errors.append({
            "collector": "windows.msi", "error": "FAILED", "detail": "INJECTED_DIAGNOSTIC_SECRET",
        })

    async def collect(scan_id, _, started):
        status = "PARTIAL_SUCCESS" if partial else "SUCCESS"
        return queue.ScanResult(status, payload=normalize(raw, scan_id=scan_id, started_at=started, status=status))

    monkeypatch.setattr(queue, "collect_scan", collect)
    await queue.create_scan(asset_id)
    assert await queue.process_next_scan(asyncio.Event())


async def file_response(client, selection):
    response = await client.post(BASE + "/download", json=selection)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/json"
    assert response.headers["content-disposition"].startswith('attachment; filename="inventory-')
    assert int(response.headers["content-length"]) == len(response.content)
    schema = json.loads(SCHEMA_PATH.read_text())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(response.json())
    return response


def test_schema_matches_models_and_validates_example():
    schema = json.loads(SCHEMA_PATH.read_text())
    Draft202012Validator.check_schema(schema)
    assert {k: v for k, v in schema.items() if k != "$schema"} == exporter.InventoryExport.model_json_schema()
    example = json.loads(EXAMPLE.read_text())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(example)
    assert exporter.InventoryExport.model_validate(example).assets


@requires_postgres
async def test_export_one_asset_unicode_secrets_partial_and_repeat(client, postgres, monkeypatch):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    async with sessions.begin() as db:
        credential = Credential(name="INJECTED_CREDENTIAL_NAME", type="winrm_password", username="INJECTED_USERNAME",
                                encrypted_secret="INJECTED_CREDENTIAL_SECRET")
        db.add(credential)
        await db.flush()
        asset = await db.get(Asset, asset_id)
        asset.credential_id = credential.id
    await save_scan(monkeypatch, asset_id, partial=True)
    async with sessions.begin() as db:
        # An unverified legacy observation must survive the failed MSI source.
        db.add(Software(asset_id=asset_id, name="Legacy App", version="unknown", source="msi",
                        ecosystem="windows", architecture="unknown", active=True,
                        observation_status="STALE", evidence={"password": "INJECTED_LEGACY_SECRET"}))
    response = await file_response(client, {"asset_ids": [asset_id]})
    assert "Криптография 🛡".encode() in response.content
    assert b"INJECTED_" not in response.content
    first = response.json()
    second = (await file_response(client, {"asset_ids": [asset_id, asset_id]})).json()
    assert first["export_id"] != second["export_id"]
    assert first["assets"] == second["assets"]
    entry = first["assets"][0]
    assert UUID(entry["asset_id"])
    assert entry["last_scan"]["status"] == "PARTIAL_SUCCESS"
    assert entry["last_successful_detection_at"] is None
    assert entry["completeness"] == "STALE"
    assert entry["os"]["edition"] == "ServerDatacenter" and entry["os"]["ubr"] == 5936
    assert entry["updates"][0]["kb"] == "KB5039217"
    assert entry["components"][0]["role_type"] == "Role"
    active, stale = entry["software"]
    assert active["raw_version"] == active["version"] == "1:3.1-2+deb12u1"
    assert active["release"] == "2+deb12u1" and active["cpe"] is None and active["purl"] is None
    assert stale["version"] is None and stale["architecture"] is None and stale["observation_status"] == "STALE"
    assert {row["source"] for row in entry["collectors"]} == {"msi", "dpkg"}
    assert entry["errors"] == [{"collector": "windows.msi", "status": "FAILED"}]
    preview = await client.post(BASE + "/preview", json={"asset_ids": [asset_id]})
    assert preview.json() == {"assets": 1, "software": 2, "incomplete_assets": 1}


@requires_postgres
async def test_selected_all_os_filter_and_unknown_values(client, postgres):
    sessions, _, _ = postgres
    ids = [await add_asset(sessions) for _ in range(3)]
    async with sessions.begin() as db:
        await db.execute(update(Asset).where(Asset.id == ids[2]).values(platform="linux"))
    selected = (await file_response(client, {"asset_ids": ids[:2]})).json()["assets"]
    all_assets = (await file_response(client, {})).json()["assets"]
    linux = (await file_response(client, {"platform": "linux"})).json()["assets"]
    assert len(selected) == 2 and len(all_assets) == 3 and len(linux) == 1
    assert selected == all_assets[:2]
    assert linux[0]["os"] is None and linux[0]["last_scan"] is None
    assert linux[0]["completeness"] == "UNKNOWN" and linux[0]["software"] == []
    assert (await client.post(BASE + "/download", json={"asset_ids": [9999]})).status_code == 404
    assert (await client.post(BASE + "/download", json={"snapshot_id": 1, "platform": "linux"})).status_code == 422
    assert (await client.get("/api/v1/inventory/changes")).status_code == 404


@requires_postgres
async def test_historical_snapshot_isolated_from_newer_scan(client, postgres, monkeypatch):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    await save_scan(monkeypatch, asset_id)
    page = (await client.get(BASE + "/snapshots", params={"asset_id": asset_id})).json()
    snapshot_id = page["items"][0]["snapshot_id"]
    await save_scan(monkeypatch, asset_id, version="2:3.2-1+deb12u2")
    current = (await file_response(client, {"asset_ids": [asset_id]})).json()["assets"][0]
    historical = (await file_response(client, {"snapshot_id": snapshot_id})).json()["assets"][0]
    assert current["snapshot_id"] != historical["snapshot_id"]
    assert current["last_scan"]["scan_id"] != historical["last_scan"]["scan_id"]
    assert historical["software"][0]["version"] == "1:3.1-2+deb12u1"
    assert current["software"][0]["version"] == "2:3.2-1+deb12u2"
    assert current["software"][0]["software_id"] == historical["software"][0]["software_id"]


@requires_postgres
async def test_full_export_reads_one_postgres_snapshot(client, postgres, monkeypatch):
    sessions, _, _ = postgres
    first, second = [await add_asset(sessions) for _ in range(2)]
    original = exporter.project_asset

    async def project(db, row, *args):
        document = await original(db, row, *args)
        if row.id == first:
            async with sessions.begin() as other:
                await other.execute(update(Asset).where(Asset.id == second).values(hostname="Updated concurrently"))
        return document

    monkeypatch.setattr(exporter, "project_asset", project)
    exported = (await file_response(client, {})).json()["assets"]
    assert [item["hostname"] for item in exported] == ["inventory-test", "inventory-test"]
    async with sessions() as db:
        assert (await db.get(Asset, second)).hostname == "Updated concurrently"


@requires_postgres
async def test_large_file_deduplicates_and_rejects_when_over_limit(client, postgres, monkeypatch):
    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    async with sessions.begin() as db:
        db.add_all([Software(asset_id=asset_id, name=f"package-{i}", version="1.0", source="rpm",
                             ecosystem="system", architecture="x86_64") for i in range(1800)])
        db.add(Software(asset_id=asset_id, name="PACKAGE-1", version="2.0", source="rpm",
                        ecosystem="system", architecture="x86_64"))
    response = await file_response(client, {})
    assert len(response.content) > 1024 * 1024
    software = response.json()["assets"][0]["software"]
    assert len(software) == len({row["software_id"] for row in software}) == 1800
    conflicting = next(row for row in software if row["name"] == "package-1")
    assert conflicting["version"] is None and {row["version"] for row in conflicting["observations"]} == {"1.0", "2.0"}

    monkeypatch.setattr(settings, "inventory_export_max_bytes", 24 * 1024)
    oversized = await client.post(BASE + "/download", json={})
    assert oversized.status_code == 413
    assert "Content-Disposition" not in oversized.headers


@requires_postgres
async def test_old_snapshot_warns_current_export_but_remains_historically_complete(client, postgres, monkeypatch):
    from datetime import datetime, timezone

    from app.db.models import InventorySnapshot

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    await save_scan(monkeypatch, asset_id)
    async with sessions.begin() as db:
        await db.execute(update(InventorySnapshot).where(InventorySnapshot.asset_id == asset_id).values(
            collected_at=datetime(2001, 1, 1, tzinfo=timezone.utc),
        ))
    current = (await file_response(client, {})).json()["assets"][0]
    archived = (await file_response(client, {"snapshot_id": current["snapshot_id"]})).json()["assets"][0]
    assert current["completeness"] == "STALE"
    assert current["software"][0]["observation_status"] == "STALE"
    assert archived["completeness"] == "COMPLETE"
    assert archived["software"][0]["observation_status"] == "PRESENT"


@requires_postgres
async def test_selected_software_report_formats(client, postgres, monkeypatch):
    from io import BytesIO

    from docx import Document
    from openpyxl import load_workbook

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    await save_scan(monkeypatch, asset_id)
    route = f"/api/v1/exports/assets/{asset_id}/software"
    columns = ["version", "name"]
    settings = {"format": "xlsx", "columns": columns, "group": "applications"}
    preview = await client.post(route + "/preview", json=settings)
    assert preview.status_code == 200
    expected = preview.json()
    assert expected["columns"] == ["Installed version", "Software"]
    assert expected["rows"] == [["1:3.1-2+deb12u1", "Криптография 🛡"]]

    excel = await client.post(route, json=settings)
    assert excel.status_code == 200, excel.text
    assert excel.headers["content-disposition"].endswith('-software.xlsx"')
    sheet = load_workbook(BytesIO(excel.content)).active
    assert list(sheet.values) == [tuple(expected["columns"]), tuple(expected["rows"][0])]

    word = await client.post(route, json={**settings, "format": "docx"})
    assert word.status_code == 200
    table = Document(BytesIO(word.content)).tables[0]
    assert [[cell.text for cell in row.cells] for row in table.rows] == [expected["columns"], expected["rows"][0]]

    pdf = await client.post(route, json={**settings, "format": "pdf"})
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
    assert b"DejaVuSans" in pdf.content

    invalid = await client.post(route, json={**settings, "columns": ["name", "name"]})
    assert invalid.status_code == 422
    missing = await client.post("/api/v1/exports/assets/99999/software/preview", json=settings)
    assert missing.status_code == 404
    assert (await client.get("/api/v1/inventory/software")).status_code == 404
    assert (await client.get(f"/api/v1/assets/{asset_id}/inventory/compare")).status_code == 404
    assert (await client.get(f"/api/v1/assets/{asset_id}/identity-review")).status_code == 404
    assert (await client.post(f"/api/v1/assets/{asset_id}/connection-check")).status_code == 404
    assert (await client.get("/api/v1/integrations")).status_code == 404


@requires_postgres
async def test_current_inventory_export_with_browser_session(client, postgres, monkeypatch):
    from datetime import timedelta
    from secrets import token_urlsafe

    from app.core.auth import SESSION_COOKIE, token_digest
    from app.db.models import AccessRole, AccountSession, UserAccount, utcnow

    sessions, _, _ = postgres
    asset_id = await add_asset(sessions)
    await save_scan(monkeypatch, asset_id)
    token = token_urlsafe(32)
    async with sessions.begin() as db:
        role = AccessRole(name="Browser exporter", permissions=["exports:read"])
        db.add(role)
        await db.flush()
        user = UserAccount(username="browser-exporter", password_hash="fixture", role_id=role.id,
                           enabled=True, approved_at=utcnow())
        db.add(user)
        await db.flush()
        db.add(AccountSession(user_id=user.id, token_hash=token_digest(token),
                              expires_at=utcnow() + timedelta(minutes=5)))

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"X-Inventory-Request": "1"}, cookies={SESSION_COOKIE: token},
    ) as browser:
        preview = await browser.post(BASE + "/preview", json={"asset_ids": [asset_id]})
        assert preview.status_code == 200, preview.text
        assert preview.json()["assets"] == 1
        assert preview.json()["software"] == 1
        download = await file_response(browser, {"asset_ids": [asset_id]})
        assert download.json()["assets"][0]["software"][0]["name"] == "Криптография 🛡"


@requires_postgres
async def test_fleet_software_export_uses_latest_snapshots_and_vendor_search(client, postgres, monkeypatch):
    from io import BytesIO

    from openpyxl import load_workbook

    sessions, _, _ = postgres
    async with sessions.begin() as db:
        hosts = [
            Asset(hostname="alpha", ip_address="192.0.2.1", platform="windows", segment="office"),
            Asset(hostname="beta", ip_address="192.0.2.2", platform="windows", segment="plant"),
            Asset(hostname="gamma", ip_address="192.0.2.3", platform="windows"),
        ]
        db.add_all(hosts)
        await db.flush()
        alpha, beta, gamma = (host.id for host in hosts)

    async def collect(scan_id, asset_id, started):
        names = {alpha: "alpha", beta: "beta", gamma: "gamma"}
        raw = RawInventory()
        raw.system.hostname = names[asset_id]
        raw.system.platform = "windows"
        raw.coverage["registry"] = {"status": "SUCCESS"}
        raw.software.append(SoftwareItem(
            name="Chromium" if asset_id == beta else "Google Chrome" if asset_id == alpha else "Firefox",
            version="13.0", vendor="Google LLC" if asset_id != gamma else "Mozilla",
            source="registry", ecosystem="windows", architecture="x64",
        ))
        if asset_id == alpha:
            raw.software.extend([
                SoftwareItem(name="Google Chrome 13.0", version="13.0", vendor="Google LLC",
                             source="msi", ecosystem="windows", architecture="x64"),
                SoftwareItem(name="Google Updater", version="15.0", vendor="Google LLC",
                             source="registry", ecosystem="windows", architecture="x64"),
            ])
        return queue.ScanResult("SUCCESS", payload=normalize(
            raw, scan_id=scan_id, started_at=started, finished_at=started, status="SUCCESS",
        ))

    monkeypatch.setattr(queue, "collect_scan", collect)
    for asset_id in (alpha, beta, gamma, alpha):
        await queue.create_scan(asset_id)
        assert await queue.process_next_scan(asyncio.Event())

    route = BASE + "/software"
    request = {
        "query": "  gOoGle  ", "format": "xlsx", "group": "applications",
        "columns": ["asset_hostname", "name", "asset_ip", "asset_segment", "version"],
    }
    preview = await client.post(route + "/preview", json=request)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data == {
        "columns": ["Asset", "Software", "IP address", "Network segment", "Installed version"],
        "rows": [
            ["alpha", "Google Chrome", "192.0.2.1", "office", "13.0"],
            ["beta", "Chromium", "192.0.2.2", "plant", "13.0"],
        ],
        "total": 2, "assets": 2,
    }
    result = await client.post(route, json=request)
    assert result.status_code == 200
    assert list(load_workbook(BytesIO(result.content)).active.values) == [
        tuple(data["columns"]), *(tuple(row) for row in data["rows"]),
    ]
    all_rows = (await client.post(route + "/preview", json={**request, "group": "all"})).json()
    assert all_rows["total"] == 3 and all_rows["assets"] == 2

    async with sessions.begin() as db:
        host = await db.get(Asset, beta)
        host.last_scan_status = "TIMEOUT"
    fresh = (await client.post(route + "/preview", json={**request, "include_stale": False})).json()
    assert fresh["total"] == fresh["assets"] == 1
    assert fresh["rows"][0][0] == "alpha"
    invalid = await client.post(route + "/preview", json={**request, "query": "  "})
    assert invalid.status_code == 422
