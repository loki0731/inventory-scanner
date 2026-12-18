"""Verify asset scoping and persistence for script records and imported results."""
import json

from app.db.models import Asset, InventorySnapshot, Scan
from test_inventory_export import client, requires_postgres
from test_scan_queue_postgres import postgres

pytestmark = requires_postgres


async def test_script_result_history_is_scoped_to_asset(client, postgres):
    async with postgres[0].begin() as db:
        first = Asset(hostname="script-fixture", ip_address="192.0.2.21", platform="linux")
        second = Asset(hostname="other-fixture", ip_address="192.0.2.22", platform="linux")
        db.add_all([first, second])
        await db.flush()
        first_id, second_id = first.id, second.id

    base = f"/api/v1/assets/{first_id}/scripts"
    other = f"/api/v1/assets/{second_id}/scripts"
    assert (await client.get(base)).json() == {"items": [], "total": 0}
    response = await client.post(base, json={"name": "Example", "language": "bash", "script_text": "# Stored script text"})
    assert response.status_code == 201, response.text
    script = response.json()
    results = f"{base}/{script['id']}/results"
    result = {"source": "External inventory", "status": "SUCCESS", "exit_code": 0,
              "stdout": "example\n<text>", "stderr": "", "executed_at": "2026-01-02T12:00:00Z"}
    imported = await client.post(results, json=result)
    assert imported.status_code == 201, imported.text
    saved = (await client.get(results)).json()
    assert saved["total"] == 1
    assert saved["items"][0]["stdout"] == result["stdout"]
    assert saved["items"][0]["exit_code"] == 0
    assert (await client.get(other)).json() == {"items": [], "total": 0}
    assert (await client.get(f"{other}/{script['id']}/results")).status_code == 404
    assert (await client.post(f"{other}/{script['id']}/results", json=result)).status_code == 404


async def test_custom_check_saves_result_from_asset_snapshot(client, postgres):
    async with postgres[0].begin() as db:
        asset = Asset(hostname="check-fixture", ip_address="192.0.2.23", platform="linux")
        db.add(asset)
        await db.flush()
        asset_id = asset.id
        scan = Scan(asset_id=asset_id, status="SUCCESS")
        db.add(scan)
        await db.flush()
        db.add(InventorySnapshot(asset_id=asset_id, scan_id=scan.id, fingerprint="example", payload={
            "asset": {"os": {"type": "linux"}}, "software": [], "complete": True,
        }))
    base = f"/api/v1/assets/{asset_id}/scripts"
    response = await client.post(base, json={"name": "Platform check", "language": "inventory_check", "script_text": json.dumps({
        "checks": [{"kind": "host_field", "field": "platform", "equals": "linux"}],
    })})
    assert response.status_code == 201, response.text
    script_id = response.json()["id"]
    evaluated = await client.post(f"{base}/{script_id}/evaluate")
    assert evaluated.status_code == 201, evaluated.text
    assert evaluated.json()["status"] == "SUCCESS"
    assert json.loads(evaluated.json()["stdout"])["checks"][0]["status"] == "PASS"
    assert (await client.get(f"{base}/{script_id}/results")).json()["total"] == 1
    shell = await client.post(base, json={"name": "Text", "language": "bash", "script_text": "# Stored text"})
    assert (await client.post(f"{base}/{shell.json()['id']}/evaluate")).status_code == 422
