import asyncio
from datetime import date, timedelta
from io import BytesIO
from secrets import token_urlsafe

from docx import Document
from httpx import ASGITransport, AsyncClient

from openpyxl import load_workbook
from sqlalchemy import select

from app.core.auth import SESSION_COOKIE, token_digest
from app.db.models import AccessRole, AccountSession, Asset, InventorySnapshot, UserAccount, utcnow
from app.db.report_models import ReportExport
from app.main import app
from app.services.report_jobs import drain_reports
from app.services.software_report import ReportStyle, SoftwareReport, render_report
from test_inventory_export import client, requires_postgres
from test_scan_queue_postgres import postgres
from test_software_registry import fixtures, host, scan

pytestmark = requires_postgres
BASE = "/api/v1/exports/reports"


def condition(field, value, operator="eq"):
    return {"kind": "condition", "field": field, "operator": operator, "value": value}


def config(fields, **options):
    return {"columns": [{"field": field} for field in fields], **options}


async def preview(client, payload, **params):
    response = await client.post(BASE + "/preview", json=payload, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_users_report_scope_filters_sort_and_exports(client, postgres):
    from app.db.models import Scan

    windows = await host(postgres, "windows-host", "Office", "default")
    linux = await host(postgres, "linux-host", "Plant", "default")
    legacy = await host(postgres, "legacy-host", "Office", "default")
    await host(postgres, "without-inventory", "Office", "default")
    now = utcnow()
    async with postgres[0].begin() as db:
        (await db.get(Asset, linux)).platform = "linux"
        for asset_id, payload in [
            (windows, {"users": {
                "status": "PARTIAL", "collected_at": now.isoformat(), "retained": True,
                "items": [
                    {"name": r"DOMAIN\analyst", "account_type": "domain", "sid": "S-1-5-21-9-1001", "enabled": True},
                    {"name": "local-admin", "account_type": "local", "sid": "S-1-5-21-9-1002", "enabled": False},
                ],
            }}),
            (linux, {"users": {
                "status": "SUCCESS", "collected_at": now.isoformat(), "retained": False,
                "items": [{"name": "operator", "account_type": "local", "uid": 1000, "gid": 100, "shell": "/bin/bash"}],
            }}),
            (legacy, {"local_users": {
                "status": "SUCCESS", "items": [{"name": "legacy", "sid": "S-1-5-21-9-1003"}],
            }}),
        ]:
            scan_record = Scan(asset_id=asset_id, status="SUCCESS", started_at=now, finished_at=now)
            db.add(scan_record)
            await db.flush()
            db.add(InventorySnapshot(asset_id=asset_id, scan_id=scan_record.id, collected_at=now,
                                     payload=payload, fingerprint="users-fixture"))

    metadata = (await client.get(BASE + "/fields")).json()
    assert "user.name" in metadata["sources"]["users"]["layouts"]["detail"]["default_columns"]
    assert "user.name" in metadata["sources"]["users"]["filters"]
    assert "user.name" not in metadata["sources"]["assets"]["filters"]

    payload = config(["asset.hostname", "user.name", "user.account_type", "user.enabled", "user.sid",
                      "user.uid", "user.gid", "user.shell", "user.collection_status", "user.retained"],
                     data_source="users", layout="detail", sorting=[{"field": "user.name"}])
    result = await preview(client, payload)
    assert result["statistics"] == {"rows": 4, "assets": 3}
    by_name = {row[1]: row for row in result["rows"]}
    assert by_name["operator"] == ["linux-host", "operator", "local", None, None, 1000, 100,
                                   "/bin/bash", "SUCCESS", False]
    assert by_name[r"DOMAIN\analyst"] == ["windows-host", r"DOMAIN\analyst", "domain", True,
                                            "S-1-5-21-9-1001", None, None, None, "PARTIAL", True]
    assert by_name["legacy"][2] == "local"

    scoped = {**payload, "scope": {"type": "selected_assets", "asset_ids": [windows]},
              "filters": {"conditions": [condition("user.enabled", "false")]}}
    assert [row[1] for row in (await preview(client, scoped))["rows"]] == ["local-admin"]
    assert (await preview(client, payload, sort_column=1, direction="desc", limit=1))["rows"][0][1] == "operator"
    grouped = await preview(client, {**payload, "group_by": "asset.hostname"})
    assert grouped["groups"] == ["legacy-host", "linux-host", "windows-host", "windows-host"]

    dated = config(["user.name", "user.collected_at"], data_source="users", layout="detail",
                   scope={"type": "selected_assets", "asset_ids": [linux]},
                   filters={"conditions": [condition("user.collected_at", now.date().isoformat(), "gte")]})
    assert (await preview(client, dated))["rows"][0][0] == "operator"

    for format, magic in [("xlsx", b"PK"), ("docx", b"PK"), ("pdf", b"%PDF-")]:
        response = await client.post(BASE + "/download", json={**payload, "format": format})
        assert response.status_code == 200, response.text
        assert response.content.startswith(magic)
        if format == "xlsx":
            sheet = load_workbook(BytesIO(response.content))["Report"]
            assert list(sheet.values)[0][1] == "Username"
            assert {row[1] for row in list(sheet.values)[1:]} == set(by_name)
        elif format == "docx":
            document = Document(BytesIO(response.content))
            assert {row.cells[1].text for row in document.tables[-1].rows[1:]} == set(by_name)


async def test_nested_predicates_mac_and_preview_export(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    async with postgres[0].begin() as db:
        snapshot = await db.scalar(select(InventorySnapshot).where(InventorySnapshot.asset_id == east))
        snapshot.payload = {**snapshot.payload, "network": {"interfaces": [
            {"name": "eth0", "mac": "02:00:00:00:00:01", "addresses": ["192.0.2.1/24", "192.0.3.1/24"]},
            {"name": "eth1", "mac": "02:00:00:00:00:02", "addresses": ["198.51.100.1/24"]},
            {"name": "eth2", "mac": "02:00:00:00:00:03", "addresses": ["203.0.113.1/24"]},
        ]}, "system": {"ram_bytes": 2147483648, "cpu": "Example CPU"}}
    payload = config(["asset.hostname", "asset.mac", "software.name", "software.version"],
                     filters={"operator": "AND", "conditions": [
                        {"kind": "group", "operator": "OR", "conditions": [
                            condition("software.vendor", "Google"), condition("software.vendor", "Mozilla"),
                        ]},
                        {"kind": "group", "operator": "NOT", "conditions": [
                            condition("software.name", "Beta", "contains"),
                        ]},
                     ]}, sorting=[{"field": "software.version", "direction": "desc"}])
    result = await preview(client, payload, limit=1)
    assert result["rows"] == [["east", "02:00:00:00:00:01", "Google Chrome", "131.0"]]
    assert result["statistics"] == {"rows": 4, "assets": 2, "installations": 4, "products": 3, "vendors": 2}
    for format, magic in [("xlsx", b"PK"), ("docx", b"PK"), ("pdf", b"%PDF-")]:
        response = await client.post(BASE + "/download", json={**payload, "format": format})
        assert response.status_code == 200, response.text
        assert response.content.startswith(magic)
        if format == "xlsx":
            sheet = load_workbook(BytesIO(response.content))["Report"]
            assert list(sheet.values)[1] == tuple(result["rows"][0])
            assert sheet.max_row == 5
            assert sheet["D2"].data_type == "s"
            assert sheet.freeze_panes == "A2"
            assert sheet.auto_filter.ref == "A1:D5"
            exported = [list(row) for row in list(sheet.values)[1:]]
        elif format == "docx":
            document = Document(BytesIO(response.content))
            table = document.tables[-1]
            assert [[cell.text for cell in row.cells] for row in table.rows[1:]] == [[value if value is not None else "" for value in row] for row in exported]
    network = await preview(client, config(["network.name", "network.mac", "network.addresses", "network.subnets"],
        data_source="network_interfaces", layout="detail",
        filters={"conditions": [condition("network.addresses", "192.0.2.0/24", "in_subnet")]}))
    assert len(network["rows"]) == 1
    assert network["rows"][0][:2] == ["eth0", "02:00:00:00:00:01"]
    assert "192.0.3.1/24" in network["rows"][0][2]
    all_interfaces = await preview(client, config(["network.name"], data_source="network_interfaces", layout="detail"))
    assert sorted(all_interfaces["rows"]) == [["eth0"], ["eth1"], ["eth2"]]


async def test_layouts_groups_relation_and_matrix(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    await host(postgres, "unknown", "East", "office")
    vendors = (await client.get(BASE + "/options/vendors")).json()["items"]
    google = next(row["value"] for row in vendors if row["label"] == "Google")
    products = (await client.get(BASE + "/options/products", params={"vendor": google})).json()["items"]
    chrome = next(row["value"] for row in products if row["label"] == "Google Chrome")
    assert len(products) == 3
    await client.post("/api/v1/software/groups", json={"name": "Google products", "vendors": [google]})
    for source, layout, fields in [
        ("software_catalog", "by_product", ["software.name", "count.projects"]),
        ("software_catalog", "by_version", ["software.name", "software.version", "count.assets"]),
        ("software_installations", "by_vendor", ["software.vendor", "count.installations"]),
        ("software_installations", "by_asset", ["asset.hostname", "software.inventory"]),
        ("software_groups", "detail", ["group.name", "count.assets"]),
        ("software_changes", "detail", ["asset.hostname", "change.event"]),
    ]:
        result = await preview(client, config(fields, data_source=source, layout=layout))
        assert result["rows"], (source, layout)
        if source == "software_groups":
            assert result["rows"] == [["Google products", 2]]
    result = await preview(client, config(["asset.hostname"], data_source="assets", layout="by_asset",
        filters={"conditions": [{"kind": "software_absent", "conditions": {"conditions": [
            condition("software.vendor", "Google"),
        ]}}]}))
    assert result["rows"] == []
    result = await preview(client, config(["asset.hostname"], layout="matrix", matrix_products=[chrome]))
    assert result["columns"] == ["Hostname", "Google Chrome"]
    assert dict(result["rows"]) == {"east": "131.0", "west": "130.0", "unknown": "Unknown"}
    matrix_config = config(["asset.hostname"], layout="matrix", matrix_products=[chrome])
    assert (await preview(client, matrix_config, sort_column=1, direction="asc", limit=1, offset=1))["rows"] == [
        ["east", "131.0"],
    ]
    grouped = config(["software.vendor", "software.name"], group_by="software.vendor")
    sorted_groups = await preview(client, grouped, sort_column=0, direction="desc")
    assert sorted_groups["groups"] == ["Mozilla", "Google", "Google", "Google", "Google"]
    result = await client.post(BASE + "/preview", json=config(["asset.hostname"], filters={"conditions": [
        condition("software.version", "1.0-beta", "lt"),
    ]}))
    assert result.status_code == 422


async def test_asset_scope_expansion_and_matrix_absence(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    other = await host(postgres, "other", "East", "office")
    await scan(monkeypatch, other, [("Another product", "1.0", "Other publisher")])
    async with postgres[0].begin() as db:
        (await db.get(Asset, east)).ip_address = "192.0.2.10"
        (await db.get(Asset, west)).ip_address = "192.0.2.2"
        snapshot = await db.scalar(select(InventorySnapshot).where(InventorySnapshot.asset_id == other))
        snapshot.payload = {**snapshot.payload, "coverage": {**snapshot.payload["coverage"], "dpkg": {"status": "EMPTY"}}}
    payload = config(["asset.ip", "software.name"], sorting=[{"field": "asset.ip"}],
        filters={"conditions": [condition("software.vendor", "Google")]})
    assert (await preview(client, payload))["rows"][0][0] == "192.0.2.2"
    expanded = await preview(client, {**payload, "software_mode": "all_on_matching_assets",
        "scope": {"type": "selected_projects", "values": ["East"]}})
    assert {row[1] for row in expanded["rows"]} == {"Google Chrome", "Google Chrome Beta", "Криптография"}
    scoped = await preview(client, config(["asset.id", "asset.hostname"], data_source="assets", layout="by_asset",
        scope={"type": "selected_networks", "values": ["192.0.2.8/29"]}))
    assert scoped["rows"] == [[str(east), "east"]]
    products = (await client.get(BASE + "/options/products", params={"q": "Google Chrome"})).json()["items"]
    chrome = next(row["value"] for row in products if row["label"] == "Google Chrome")
    pivot = await preview(client, config(["asset.hostname"], layout="matrix", matrix_products=[chrome], matrix_value="count"))
    assert dict(pivot["rows"]) == {"east": 1, "west": 1, "other": 0}
    response = await client.post(BASE + "/download", json=config(["asset.hostname"], layout="matrix",
        matrix_products=[chrome], format="pdf", group_by="asset.hostname",
        options={"cover_page": True, "page_size": "A4", "orientation": "portrait", "wrap": False}))
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")


async def report_account(sessions, name, permissions):
    token = token_urlsafe(32)
    async with sessions.begin() as db:
        role = AccessRole(name=name, permissions=permissions)
        db.add(role)
        await db.flush()
        user = UserAccount(username=name, password_hash="fixture", role_id=role.id, enabled=True, approved_at=utcnow())
        db.add(user)
        await db.flush()
        db.add(AccountSession(token_hash=token_digest(token), user_id=user.id, expires_at=utcnow() + timedelta(hours=1)))
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       cookies={SESSION_COOKIE: token}, headers={"x-inventory-request": "1"})


async def test_report_templates_ownership_sharing_import_and_run(client, postgres, monkeypatch):
    east, _ = await fixtures(postgres, monkeypatch)
    owner = await report_account(postgres[0], "report-owner", ["inventory:read", "exports:read", "access:manage"])
    viewer = await report_account(postgres[0], "report-viewer", ["inventory:read", "exports:read"])
    limited = await report_account(postgres[0], "report-limited", ["inventory:read"])
    payload = {"name": "Google releases", "description": "Initially local", "configuration": config(
        ["software.name", "software.version"], filters={"conditions": [condition("software.vendor", "Google")]}
    )}
    async with owner, viewer, limited:
        saved = await owner.post(BASE + "/templates", json=payload)
        assert saved.status_code == 201, saved.text
        url = BASE + "/templates/" + str(saved.json()["id"])
        assert (await viewer.get(url)).status_code == 404
        assert (await limited.get(BASE + "/templates")).status_code == 403
        shared = {**payload, "visibility": "shared"}
        assert (await viewer.post(BASE + "/templates", json=shared)).status_code == 403
        assert (await owner.put(url, json=shared)).status_code == 200
        loaded = (await viewer.get(url)).json()
        assert not loaded["editable"] and loaded["visibility"] == "shared"
        assert (await viewer.put(url, json=shared)).status_code == 403
        copy = await viewer.post(url + "/copy")
        assert copy.status_code == 201 and copy.json()["visibility"] == "personal"
        assert (await owner.get(BASE + "/templates/" + str(copy.json()["id"]))).status_code == 404
        assert (await preview(viewer, loaded["configuration"]))["statistics"]["rows"] == 4
        await scan(monkeypatch, east, [("Google Chrome", "133.0", "Google LLC")])
        assert ["Google Chrome", "133.0"] in (await preview(viewer, loaded["configuration"]))["rows"]
        imported = await viewer.post(BASE + "/templates/import", json=payload)
        again = await viewer.post(BASE + "/templates/import", json=payload)
        assert imported.json()["imported"] and not again.json()["imported"]
        assert again.json()["template"]["id"] == imported.json()["template"]["id"]
        assert (await owner.delete(url)).status_code == 204
        assert (await viewer.get(url)).status_code == 404


async def test_queued_export_content_history_replay_expiry_and_access(client, postgres, monkeypatch):
    east, _ = await fixtures(postgres, monkeypatch)
    viewer = await report_account(postgres[0], "other-export-user", ["inventory:read", "exports:read"])
    payload = config(["asset.hostname", "software.version"], filename="report.xlsx",
                     filters={"conditions": [condition("software.vendor", "Google")]})
    assert (await preview(client, payload, limit=1))["statistics"]["rows"] == 4
    first = await client.post(BASE + "/exports", json=payload)
    assert first.status_code == 202 and first.json()["status"] == "Pending"
    url = BASE + "/exports/" + str(first.json()["id"])
    async with viewer:
        assert (await viewer.get(url)).status_code == 404
        assert (await viewer.get(url + "/file")).status_code == 404
        assert (await viewer.delete(url + "/file")).status_code == 404
    await drain_reports(asyncio.Event(), postgres[0])
    completed = (await client.get(url)).json()
    assert completed["status"] == "Completed" and completed["rows"] == completed["processed_rows"] == 4
    assert completed["assets"] == 2 and completed["size_bytes"] > 0
    file = await client.get(url + "/file")
    assert len(file.content) == completed["size_bytes"]
    assert load_workbook(BytesIO(file.content))["Report"].max_row == 5
    await scan(monkeypatch, east, [("Google Chrome", "133.0", "Google LLC")])
    repeated = await client.post(url + "/repeat")
    repeat_id = repeated.json()["id"]
    await drain_reports(asyncio.Event(), postgres[0])
    repeat_url = BASE + "/exports/" + str(repeat_id)
    again = await client.get(repeat_url + "/file")
    sheet = load_workbook(BytesIO(again.content))["Report"]
    assert ("east", "133.0") in list(sheet.values)
    assert (await client.delete(repeat_url + "/file")).status_code == 204
    assert (await client.get(repeat_url + "/file")).status_code == 404
    cancelled = await client.post(url + "/repeat")
    cancel_url = BASE + "/exports/" + str(cancelled.json()["id"])
    assert (await client.post(cancel_url + "/cancel")).status_code == 204
    assert (await client.get(cancel_url)).json()["status"] == "Cancelled"
    async with postgres[0].begin() as db:
        (await db.get(ReportExport, first.json()["id"])).expires_at = utcnow() - timedelta(seconds=1)
    await drain_reports(asyncio.Event(), postgres[0])
    assert (await client.get(url + "/file")).status_code == 404
    assert (await client.get(BASE + "/exports")).json()["items"][0]["status"] == "Cancelled"


async def test_absence_confirmed_only_with_complete_current_coverage(client, postgres, monkeypatch):
    east, west = await fixtures(postgres, monkeypatch)
    complete = await host(postgres, "complete", "West", "other")
    await scan(monkeypatch, complete, [])
    async with postgres[0].begin() as db:
        snapshot = await db.scalar(select(InventorySnapshot).where(InventorySnapshot.asset_id == complete))
        snapshot.payload = {**snapshot.payload, "coverage": {**snapshot.payload["coverage"], "dpkg": {"status": "EMPTY"}}}
    await scan(monkeypatch, west, status="PARTIAL_SUCCESS", source="dpkg")
    relation = {"kind": "software_absent", "conditions": {"conditions": [condition("software.name", "Google Chrome")]}}
    payload = config(["asset.hostname"], data_source="assets", layout="by_asset")
    assert (await preview(client, {**payload, "filters": {"conditions": [relation]}}))["rows"] == [["complete"]]
    result = await preview(client, {**payload, "filters": {"operator": "NOT", "conditions": [relation]}})
    assert result["rows"] == [["east"]]
    non_google = await preview(client, config(["software.name"], filters={"conditions": [
        condition("software.vendor", "Google", "ne"),
    ]}))
    assert non_google["rows"] == [["Криптография"]]


def test_document_options_preserve_typed_cells_and_wide_word_table():
    report = SoftwareReport(
        "Отчёт", ["=1+1", "Version", "MAC", "Serial", "Installed", "Count"] + [f"C{i}" for i in range(18)],
        [1.0] * 24,
        [["=HYPERLINK()", "01.002", "00:00:00:00:00:01", "000123456789012345", date(2026, 12, 16), 45]
         + ["Длинное значение"] * 18],
        style=ReportStyle(page_size="A4", orientation="portrait", repeat_header=True, page_numbers=True,
                          font_size=8, auto_width=True, cover=True),
    )
    sheet = load_workbook(BytesIO(render_report(report, "xlsx")))["Software"]
    assert sheet["A1"].data_type == sheet["A2"].data_type == "s"
    assert sheet["A2"].value == "=HYPERLINK()"
    assert [sheet.cell(2, n).value for n in (2, 3, 4)] == ["01.002", "00:00:00:00:00:01", "000123456789012345"]
    assert sheet["E2"].value.date() == date(2026, 12, 16)
    assert sheet["F2"].data_type == "n" and sheet["F2"].value == 45
    assert sheet["A2"].alignment.wrap_text and sheet.auto_filter.ref == "A1:X2"
    doc = Document(BytesIO(render_report(report, "docx")))
    assert doc.sections[0].page_width < doc.sections[0].page_height
    assert doc.sections[0].different_first_page_header_footer
    assert 'behindDoc="1"' in doc.sections[0].first_page_header.paragraphs[0]._p.xml
    assert len(doc.inline_shapes) == 1
    assert doc.paragraphs[2].text == "Отчёт"
    assert "PAGE" in doc.sections[0].footer.paragraphs[0]._p.xml
    assert "tblHeader" in doc.tables[0].rows[0]._tr.xml
    assert len(doc.tables) > 1
    assert [cell.text for table in doc.tables for cell in table.rows[0].cells] == report.headers
    assert doc.tables[-1].rows[1].cells[-1].text == "Длинное значение"
