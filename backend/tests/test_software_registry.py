"""Exercise the software registry through its PostgreSQL and HTTP entry points."""
import asyncio
from datetime import datetime, timedelta
from io import BytesIO
from secrets import token_urlsafe

from docx import Document
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
import pytest
from sqlalchemy import update

from app.core.auth import SESSION_COOKIE, token_digest
from app.db.models import AccessRole, AccountSession, Asset, UserAccount, utcnow
from app.db.software_registry import installations
from app.domain.inventory import RawInventory, SoftwareItem
from app.main import app
from app.normalization.normalizer import normalize
from app.services import scan_queue as queue
from test_inventory_export import client, requires_postgres
from test_scan_queue_postgres import postgres

BASE = "/api/v1/software"
REPORT = "/api/v1/exports/inventory/software/registry"
pytestmark = requires_postgres


async def host(postgres, name, project, segment, platform="windows"):
    async with postgres[0].begin() as db:
        item = Asset(hostname=name, ip_address="192.0.2.1", platform=platform, projects=[project],
                     tags=["Workstations"], segment=segment)
        db.add(item)
        await db.flush()
        return item.id


async def scan(monkeypatch, asset, packages=None, status="SUCCESS", source="registry", os="Windows 10", services=None, platform="windows"):
    data = RawInventory()
    data.system.platform = platform
    data.system.os_name = os
    data.coverage[source] = {"status": "FAILED" if status in {"FAILED", "PARTIAL_SUCCESS"} else
                            "SUCCESS" if packages else "EMPTY"}
    if services is not None:
        data.services = services
        data.coverage["service"] = {"status": "SUCCESS" if services else "EMPTY"}
    for name, version, publisher in packages or []:
        data.software.append(SoftwareItem(name, version, vendor=publisher, source=source, architecture="x64"))

    async def collect(scan_id, _, started):
        return queue.ScanResult(status, payload=normalize(data, scan_id=scan_id, started_at=started, status=status)
                                if status != "FAILED" else None)

    monkeypatch.setattr(queue, "collect_scan", collect)
    await queue.create_scan(asset)
    assert await queue.process_next_scan(asyncio.Event())


async def query(client, **selection):
    response = await client.post(BASE + "/query", json=selection)
    assert response.status_code == 200, response.text
    return response.json()


def rule(field, operator, *values, exclude=False):
    return {"field": field, "operator": operator, "values": list(values), "exclude": exclude}


async def fixtures(postgres, monkeypatch):
    east = await host(postgres, "east", "East", "office")
    west = await host(postgres, "west", "West", "plant")
    await scan(monkeypatch, east, [("Google Chrome", "131.0", "Google LLC"),
                                  ("Google Chrome Beta", "130.0", "Google LLC"),
                                  ("Криптография", "3.01", "Mozilla Corporation")])
    await scan(monkeypatch, west, [("google-chrome-stable", "130.0", "Google Inc."),
                                  ("Google Drive", "91.0", "Google Inc.")], source="dpkg")
    return east, west


async def test_global_catalog_and_combined_filters(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    vendors = await query(client, view="vendors")
    google = next(row for row in vendors["items"] if row["vendor"] == "Google")
    assert google["assets"] == 2 and google["products"] == 3 and google["installations"] == 4
    products = await query(client, view="products", vendor_id=google["id"])
    chrome = next(row for row in products["items"] if row["name"] == "Google Chrome")
    assert chrome["versions"] == chrome["projects"] == chrome["assets"] == 2
    assert set(chrome["original_names"]) == {"Google Chrome", "google-chrome-stable"}
    assert any(row["name"] == "Google Chrome Beta" for row in products["items"])
    for name, product_id in [("Zeta", chrome["id"]), ("Alpha", next(
        row["id"] for row in products["items"] if row["name"] == "Google Drive"
    ))]:
        group = await client.post(BASE + "/groups", json={"name": name, "products": [product_id]})
        assert group.status_code == 201, group.text
    by_group = await query(client, view="products", sort="groups", descending=True, offset=1, limit=1)
    assert [row["name"] for row in by_group["items"]] == ["Google Drive"]
    group_list = await client.get(BASE + "/groups", params={"sort": "name", "direction": "desc", "limit": 1})
    assert [row["name"] for row in group_list.json()["items"]] == ["Zeta"]
    installs = await query(client, product_id=chrome["id"], sort="version", descending=True, limit=1)
    assert installs["total"] == 2 and len(installs["items"]) == 1
    assert set(installs["items"][0]["sources"]) == {"registry"}
    assert installs["items"][0]["os"] == "Windows 10"
    assert installs["items"][0]["last_successful_inventory"]
    assets = await query(client, view="assets", vendor_id=google["id"])
    assert {row["asset_id"] for row in assets["items"]} == {east, west}
    assert {row["ip"] for row in assets["items"]} == {"192.0.2.1"}
    assert {row["segment"] for row in assets["items"]} == {"office", "plant"}
    filtered = await query(client, rules=[
        rule("vendor", "equals", "Google"), rule("project", "equals", "East", "West"),
        rule("os", "starts_with", "windows"), rule("name", "not_contains", "Beta"),
        rule("subnet", "equals", "192.0.2.0/24"), rule("version", "lt", "131.0.0"),
        rule("asset_group", "equals", "Workstations"),
    ])
    assert {row["name"] for row in filtered["items"]} == {"Google Chrome", "Google Drive"}
    assert all(row["version"] != "131.0" for row in filtered["items"])
    assert (await query(client, query="west google chrome"))["total"] == 1
    assert (await query(client, rules=[rule("fqdn", "empty")]))["total"] == 5


async def test_static_dynamic_group_aliases_and_copy(client, postgres, monkeypatch):
    await fixtures(postgres, monkeypatch)
    catalog = await query(client, view="products")
    chrome = next(row for row in catalog["items"] if row["name"] == "Google Chrome")
    static = await client.post(BASE + "/groups", json={"name": "Browsers", "products": [chrome["id"]]})
    assert static.status_code == 201, static.text
    group_id = static.json()["id"]
    details = await client.get(f"{BASE}/groups/{group_id}")
    assert details.json()["statistics"]["assets"] == 2
    products = await query(client, view="products", group_id=group_id)
    assert products["items"][0]["groups"][0]["name"] == "Browsers"
    payload = {"name": "Legacy", "type": "dynamic", "logic": "OR", "rules": [
        rule("vendor", "equals", "Google"), rule("name", "equals", "Криптография"),
        rule("name", "contains", "Beta", exclude=True),
    ]}
    preview = await client.post(BASE + "/groups/preview", json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()["total"] == 4
    payload["logic"] = "AND"
    preview = await client.post(BASE + "/groups/preview", json=payload)
    assert preview.json()["total"] == 0
    payload["rules"] = [rule("name", "starts_with", "Google Chrome"), rule("version", "lt", "131"),
                        rule("name", "contains", "Beta", exclude=True)]
    dynamic = await client.post(BASE + "/groups", json=payload)
    assert dynamic.status_code == 201, dynamic.text
    dynamic_id = dynamic.json()["id"]
    assets = await client.get(f"{BASE}/groups/{dynamic_id}/assets")
    assert [row["hostname"] for row in assets.json()["items"]] == ["west"]
    copied = await client.post(f"{BASE}/groups/{dynamic_id}/copy", params={"name": "Legacy copy"})
    assert copied.status_code == 201
    assert copied.json()["definition"] == dynamic.json()["definition"]
    changed = await client.patch(f"{BASE}/groups/{dynamic_id}", json={"description": "Former versions"})
    assert changed.status_code == 200 and changed.json()["description"] == "Former versions"
    assert changed.json()["definition"] == dynamic.json()["definition"]
    assert (await client.delete(f"{BASE}/groups/{group_id}")).status_code == 204
    aliased = await client.put(BASE + "/aliases", json={"kind": "vendor", "original": "Google LLC", "normalized": "Alphabet"})
    assert aliased.status_code == 200, aliased.text
    result = await query(client, rules=[rule("vendor", "equals", "Alphabet")])
    assert result["total"] == 4 and result["items"][0]["original_vendor"] in {"Google LLC", "Google Inc."}
    assert (await client.delete(BASE + "/aliases", params={"kind": "vendor", "original": "Google"})).status_code == 204


async def test_database_server_group_labels_require_running_server_software(client, postgres, monkeypatch):
    from app.db.models import DatabaseProductCatalog
    from sqlalchemy import select

    async with postgres[0]() as db:
        products = (await db.scalars(select(DatabaseProductCatalog))).all()
        assert len(products) == 12

    asset = await host(postgres, "database-fixture", "Test", "default")
    await scan(monkeypatch, asset, [
        ("PostgreSQL", "1.0", "Example"),
        ("MySQL Server", "1.0", "Example"),
        ("MySQL Workbench", "1.0", "Example"),
        ("Firebird Embedded", "1.0", "Example"),
        ("Firebird", "1.0", "Example"),
    ], services=[
        {"display_name": "PostgreSQL", "state": "Stopped"},
        {"display_name": "MySQL Server", "state": "Running"},
        {"display_name": "Firebird Embedded", "state": "Running"},
    ])
    result = await client.get(f"/api/v1/assets/{asset}")
    assert result.status_code == 200
    assert {label["name"] for label in result.json()["software_labels"]} == {"DB · MySQL Server"}

    await scan(monkeypatch, asset, [("MySQL Server", "1.0", "Example")], services=[])
    result = await client.get(f"/api/v1/assets/{asset}")
    assert not result.json()["software_labels"]

    linux = await host(postgres, "linux-fixture", "Test", "default", platform="linux")
    await scan(monkeypatch, linux, [("postgresql-server", "1.0", "Example")], source="rpm", platform="linux", os="Linux")
    result = await client.get(f"/api/v1/assets/{linux}")
    assert not result.json()["software_labels"]

    portable = await host(postgres, "portable-fixture", "Test", "default")
    await scan(monkeypatch, portable, [("Firebird Server", "1.0", "Example")], source="user_app")
    result = await client.get(f"/api/v1/assets/{portable}")
    assert result.status_code == 200
    assert not result.json()["software_labels"]


async def test_seeded_antivirus_groups_match_installation_names(client, postgres, monkeypatch):
    metadata = await client.get(BASE + "/groups", params={"q": "AV ·"})
    assert metadata.status_code == 200 and metadata.json()["total"] >= 8
    assert all(group["definition"]["asset_label"] for group in metadata.json()["items"])
    asset = await host(postgres, "inventory-fixture", "Test", "default")
    await scan(monkeypatch, asset, [
        ("Kaspersky Endpoint Security for Windows", "1.0", "Example"),
        ("ESET Endpoint Security", "1.0", "Example"),
        ("Kaspersky Security Center", "1.0", "Example"),
    ])
    result = await client.get(f"/api/v1/assets/{asset}")
    assert result.status_code == 200
    assert {label["name"] for label in result.json()["software_labels"]} == {
        "AV · Kaspersky Endpoint Security", "AV · ESET Endpoint Security",
    }


async def test_opt_in_software_group_asset_labels(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    catalog = (await query(client, view="products"))["items"]
    chrome = next(row["id"] for row in catalog if row["name"] == "Google Chrome")
    first = await client.post(BASE + "/groups", json={
        "name": "Browser", "products": [chrome], "asset_label": True,
    })
    second = await client.post(BASE + "/groups", json={
        "name": "Office tools", "type": "dynamic", "asset_label": True,
        "rules": [rule("name", "equals", "Google Chrome Beta")],
    })
    hidden = await client.post(BASE + "/groups", json={"name": "Products", "products": [chrome]})
    assert first.status_code == second.status_code == hidden.status_code == 201
    listing = await client.get("/api/v1/assets")
    labels = {row["id"]: [item["name"] for item in row["software_labels"]] for row in listing.json()["items"]}
    assert labels[east] == ["Browser", "Office tools"]
    assert labels[west] == ["Browser"]
    details = await client.get(f"/api/v1/assets/{east}")
    assert [item["name"] for item in details.json()["software_labels"]] == labels[east]

    await scan(monkeypatch, east, status="FAILED")
    stale = (await client.get(f"/api/v1/assets/{east}")).json()["software_labels"]
    assert all(item["stale"] for item in stale)

    response = await client.patch(BASE + "/groups/" + str(first.json()["id"]), json={"asset_label": False})
    assert response.status_code == 200 and not response.json()["definition"]["asset_label"]
    details = await client.get(f"/api/v1/assets/{east}")
    assert [item["name"] for item in details.json()["software_labels"]] == ["Office tools"]


async def test_removable_software_no_longer_active_after_rescan(client, postgres, monkeypatch):
    asset = await host(postgres, "storage-host", "Work", "default")
    for detected in (False, True):
        raw = RawInventory()
        raw.system.platform = "windows"
        raw.system.hostname = "storage-host"
        raw.coverage["registry"] = {"status": "PARTIAL"}
        if detected:
            raw.system.storage_devices = [
                {"name": "E:", "type": "USB", "removable": True, "software_scan": False},
            ]
        raw.software.append(SoftwareItem("USB app", "1.0", vendor="Example", source="registry",
                                         ecosystem="windows", evidence={"install_location": r"E:\Tools\tool.exe"}))
        raw.software.append(SoftwareItem("Disk app", "1.0", vendor="Example", source="registry",
                                         ecosystem="windows", evidence={"install_location": r"C:\Tools\tool.exe"}))

        async def collect(scan_id, _, started):
            return queue.ScanResult("PARTIAL_SUCCESS", payload=normalize(
                raw, scan_id=scan_id, started_at=started, status="PARTIAL_SUCCESS"))
        monkeypatch.setattr(queue, "collect_scan", collect)
        await queue.create_scan(asset)
        assert await queue.process_next_scan(asyncio.Event())
        names = {row["name"] for row in (await query(client, asset_id=asset))["items"]}
        assert names == ({"Disk app"} if detected else {"Disk app", "USB app"})

    removed = await query(client, asset_id=asset, active_only=False)
    assert {row["name"]: row["status"] for row in removed["items"]} == {
        "USB app": "REMOVED", "Disk app": "PRESENT",
    }


async def test_installed_application_policy_replaces_old_filesystem_observations(client, postgres, monkeypatch):
    from pathlib import Path
    from runpy import run_path
    from sqlalchemy import select
    from app.db.models import InventorySnapshot, Scan, Software
    from app.services.scan_service import _upsert_current_inventory
    from app.services.software_registry_projection import projected_rows, registry_update

    asset = await host(postgres, "application-host", "Work", "default")
    raw = RawInventory()
    raw.system.platform = "windows"
    raw.system.hostname = "application-host"
    raw.coverage["registry"] = {"status": "PARTIAL"}
    raw.coverage["filesystem"] = {"status": "PARTIAL"}
    raw.system.storage_devices = [
        {"name": "C:", "type": "Fixed", "removable": False, "software_scan": True},
    ]
    raw.software.extend([
        SoftwareItem("BAS-W 1.0", "1.0", vendor="NTC CONTACT", source="registry", ecosystem="windows",
                     evidence={"install_location": r"C:\Program Files\NTC CONTACT\BAS-W"}),
        SoftwareItem("BAS-W", "1.0", vendor="NTC CONTACT", source="filesystem", ecosystem="windows",
                     evidence={"path": r"G:\Tools\BasWSetup_x64.exe"}),
        SoftwareItem("Flash Tool", "1.0", source="filesystem", ecosystem="windows",
                     evidence={"path": r"G:\Tools\Tool.exe"}),
    ])

    # Seed the observations produced by an older release before running the data migration.
    async with postgres[0].begin() as db:
        now = utcnow()
        scan_record = Scan(asset_id=asset, status="PARTIAL_SUCCESS", started_at=now, finished_at=now)
        db.add(scan_record)
        await db.flush()
        payload = normalize(raw, scan_id=scan_record.id, started_at=now, status="PARTIAL_SUCCESS")
        payload["software"] = [
            {**row, "install_path": row["evidence"].get("install_location") or row["evidence"].get("path")}
            for row in payload["software"]
        ]
        snapshot = InventorySnapshot(asset_id=asset, scan_id=scan_record.id, collected_at=now,
                                     payload=payload, fingerprint="legacy")
        db.add(snapshot)
        await _upsert_current_inventory(db, asset, payload["software"], payload["coverage"])
        rows = projected_rows(asset, payload, now)
        await db.execute(registry_update(), list(rows.values()))

    before = await query(client, asset_id=asset)
    assert before["total"] == 2
    assert next(row for row in before["items"] if row["name"] == "BAS-W")["sources"] == ["filesystem", "registry"]

    migration = Path(__file__).resolve().parents[1] / "alembic/versions/0023_installed_application_inventory.py"
    cleanup = run_path(str(migration))["update_active_inventory"]
    async with postgres[0].begin() as db:
        await db.run_sync(lambda session: cleanup(session.connection()))
        assert {row.source for row in (await db.scalars(select(Software).where(
            Software.asset_id == asset, Software.active.is_(True)
        ))).all()} == {"registry"}
        historical = (await db.scalars(select(InventorySnapshot).where(InventorySnapshot.asset_id == asset))).one()
        assert {row["source"] for row in historical.payload["software"]} == {"registry", "filesystem"}

    async def verify():
        current = await query(client, asset_id=asset)
        assert current["total"] == 1
        assert current["items"][0]["name"] == "BAS-W"
        assert current["items"][0]["sources"] == ["registry"]
        result = await client.get(f"/api/v1/assets/{asset}/inventory")
        assert result.status_code == 200
        assert [row["sources"] for row in result.json()["software"]] == [["registry"]]

    await verify()

    # Simulate another result from an old collector without the policy marker.
    async def collect(scan_id, _, started):
        return queue.ScanResult("PARTIAL_SUCCESS", payload=normalize(
            raw, scan_id=scan_id, started_at=started, status="PARTIAL_SUCCESS"))
    monkeypatch.setattr(queue, "collect_scan", collect)
    await queue.create_scan(asset)
    assert await queue.process_next_scan(asyncio.Event())
    await verify()


async def test_projection_versions_failures_removal_reappearance(client, postgres, monkeypatch):
    asset = await host(postgres, "admin216", "Work", "default")
    app_1c = [(f"1C:Enterprise 8 ({version})", version, "1C-Soft")
              for version in ("8.3.10.2299", "8.3.16.1148", "8.3.19.1264", "8.3.21.1484",
                              "8.3.25.1501", "8.3.26.1521", "8.3.27.1989")]
    chrome = [("Google Chrome", "10.1", "Google LLC")]
    await scan(monkeypatch, asset, app_1c + chrome)
    first = await query(client)
    assert first["total"] == 8
    await scan(monkeypatch, asset, app_1c + chrome)
    assert (await query(client))["total"] == 8
    assert (await query(client, view="changes"))["total"] == 8
    await scan(monkeypatch, asset, status="FAILED")
    failed = await query(client)
    assert failed["total"] == 8 and failed["statistics"]["outdated"] == 1
    await scan(monkeypatch, asset, status="PARTIAL_SUCCESS")
    partial = await query(client)
    assert partial["total"] == 8 and all(row["status"] == "STALE" for row in partial["items"])
    latest = [("Google Chrome", "11.1", "Google LLC")]
    await scan(monkeypatch, asset, app_1c + latest)
    history = await query(client, view="changes", rules=[rule("event_type", "equals", "version_changed")])
    assert history["total"] == 1
    assert history["items"][0]["old_value"]["version"] == "10.1"
    assert history["items"][0]["new_value"]["version"] == "11.1"
    await scan(monkeypatch, asset, app_1c)
    assert (await query(client))["total"] == 7
    removed = await query(client, rules=[rule("status", "equals", "REMOVED")])
    assert removed["total"] == 2
    await scan(monkeypatch, asset, app_1c + latest)
    assert (await query(client, view="changes", rules=[rule("event_type", "equals", "reappeared")]))["total"] == 1


async def test_partial_windows_inventory_dates_for_hosts_and_confirmed_software(client, postgres, monkeypatch):
    asset = await host(postgres, "partial-win", "Office", "default")
    older = ("Older application", "1.0", "Example")
    current = ("Current application", "2.0", "Example")
    await scan(monkeypatch, asset, [older])
    first = (await query(client, asset_id=asset))["items"][0]
    older_date = datetime.fromisoformat(first["last_successful_inventory"])

    await scan(monkeypatch, asset, [current], status="PARTIAL_SUCCESS")
    listed = (await client.get(f"/api/v1/assets/{asset}")).json()
    scanned_at = datetime.fromisoformat(listed["last_scan_at"])
    assert listed["last_scan_status"] == "PARTIAL_SUCCESS" and scanned_at > older_date

    entries = {item["name"]: item for item in (await query(client, asset_id=asset))["items"]}
    confirmed, stale = entries[current[0]], entries[older[0]]
    assert confirmed["status"] == "PRESENT"
    assert datetime.fromisoformat(confirmed["last_successful_inventory"]) == scanned_at
    assert stale["status"] == "STALE"
    assert datetime.fromisoformat(stale["last_successful_inventory"]) == older_date
    async with postgres[0].begin() as db:
        await db.execute(update(installations).where(installations.c.asset_id == asset,
                         installations.c.base_name == current[0]).values(last_successful_inventory=None))
    legacy = await query(client, asset_id=asset, rules=[rule("name", "equals", current[0])])
    assert datetime.fromisoformat(legacy["items"][0]["last_successful_inventory"]) == scanned_at

    # A host keeps its own inventory date even when the selection contains only stale software.
    hosts = await query(client, view="assets", asset_id=asset, rules=[rule("name", "equals", older[0])])
    assert datetime.fromisoformat(hosts["items"][0]["last_successful_inventory"]) == scanned_at

    scope = {"type": "selected_assets", "asset_ids": [asset]}
    config = {"data_source": "assets", "layout": "by_asset", "scope": scope, "columns": [{"field": "asset.last_success"}]}
    report = "/api/v1/exports/reports/preview"
    preview = await client.post(report, json=config)
    assert preview.status_code == 200, preview.text
    assert datetime.fromisoformat(preview.json()["rows"][0][0]) == scanned_at

    await scan(monkeypatch, asset, status="FAILED")
    hosts = await query(client, view="assets", asset_id=asset)
    assert datetime.fromisoformat(hosts["items"][0]["last_successful_inventory"]) == scanned_at
    preview = await client.post(report, json=config)
    assert datetime.fromisoformat(preview.json()["rows"][0][0]) == scanned_at


async def test_reports_use_entire_sql_selection_in_all_formats(client, postgres, monkeypatch):
    await fixtures(postgres, monkeypatch)
    selection = {"limit": 1, "offset": 1, "rules": [rule("vendor", "equals", "Google")]}
    data = {"selection": selection, "columns": ["name", "hostname", "version"],
            "sections": ["assets", "products", "versions"]}
    excel = await client.post(REPORT, json={**data, "format": "xlsx"})
    assert excel.status_code == 200, excel.text
    book = load_workbook(BytesIO(excel.content))
    assert book.sheetnames == ["Summary", "Installations", "Assets", "Products", "Versions"]
    assert book["Installations"].max_row == 5 and book["Assets"].max_row == 3
    assert all(cell.data_type == "s" for cell in book["Installations"]["C"])
    assert dict(book["Summary"].values)["Installations"] == 4
    word = await client.post(REPORT, json={**data, "format": "docx"})
    assert word.status_code == 200
    assert len(Document(BytesIO(word.content)).tables[1].rows) == 5
    pdf = await client.post(REPORT, json={**data, "format": "pdf"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    row_id = (await query(client, **selection))["items"][0]["id"]
    selected = await client.post(REPORT, json={**data, "format": "xlsx", "scope": "selected",
                                              "selection": {**selection, "selected": [row_id]}})
    book = load_workbook(BytesIO(selected.content))
    assert book["Installations"].max_row == 2 and dict(book["Summary"].values)["Installations"] == 1
    history = await client.post(REPORT, json={"format": "xlsx", "selection": {"view": "changes", "limit": 1}})
    assert load_workbook(BytesIO(history.content))["Changes"].max_row == 6


async def test_registry_checks_inventory_manage_and_export_permissions(client, postgres):
    token = token_urlsafe(32)
    async with postgres[0].begin() as db:
        role = AccessRole(name="Inventory reader", permissions=["inventory:read"])
        db.add(role)
        await db.flush()
        user = UserAccount(username="registry-reader", password_hash="fixture", role_id=role.id,
                           enabled=True, approved_at=utcnow())
        db.add(user)
        await db.flush()
        db.add(AccountSession(user_id=user.id, token_hash=token_digest(token), expires_at=utcnow() + timedelta(minutes=5)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"X-Inventory-Request": "1"}) as browser:
        assert (await browser.get(BASE + "/vendors")).status_code == 401
        browser.cookies.set(SESSION_COOKIE, token)
        assert (await browser.get(BASE + "/vendors")).status_code == 200
        assert (await browser.post(BASE + "/groups", json={"name": "No"})).status_code == 403
        assert (await browser.post(REPORT, json={"format": "xlsx", "selection": {}})).status_code == 403


async def test_migration_replays_existing_inventory(client, postgres, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from test_scan_queue_postgres import BACKEND

    asset = await host(postgres, "migration", "Warehouse", "test")
    await scan(monkeypatch, asset, [("Google Chrome", "1.0", "Google LLC")])
    await scan(monkeypatch, asset, [("Google Chrome", "2.0", "Google LLC")])
    _, locks, _ = postgres

    def downgrade_and_upgrade(connection):
        cfg = Config(str(BACKEND / "alembic.ini"))
        cfg.attributes["connection"] = connection
        command.downgrade(cfg, "0016_inventory_configuration")
        command.upgrade(cfg, "head")

    async with locks.begin() as connection:
        await connection.run_sync(downgrade_and_upgrade)
    result = await query(client)
    assert result["total"] == 1
    assert result["items"][0]["version"] == "2.0"
    history = await query(client, view="changes")
    assert [row["event_type"] for row in history["items"]] == ["version_changed", "installed"]


async def test_source_coverage_and_original_field_metadata(client, postgres, monkeypatch):
    asset = await host(postgres, "metadata", "Office", "test")
    await scan(monkeypatch, asset, [("Google Chrome", "10.1", "Google LLC")])
    await scan(monkeypatch, asset, [("Google Chrome", "10.1", "Google Inc.")])
    metadata = await query(client, view="changes", rules=[rule("event_type", "equals", "metadata_changed")])
    assert metadata["total"] == 1
    assert metadata["items"][0]["old_value"]["original_vendor"] == "Google LLC"
    assert metadata["items"][0]["new_value"]["original_vendor"] == "Google Inc."
    await scan(monkeypatch, asset, [], source="dpkg")
    observed = await query(client)
    assert observed["total"] == 1 and observed["items"][0]["status"] == "STALE"
    assert (await query(client, view="changes", rules=[rule("event_type", "equals", "removed")]))["total"] == 0
