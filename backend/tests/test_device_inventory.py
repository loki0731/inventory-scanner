import os

import pytest
from sqlalchemy import select

from app.db.models import Asset, Scan, utcnow
from app.domain.inventory import RawInventory
from app.main import app
from app.normalization.device import DeviceObservation
from app.normalization.normalizer import normalize
from app.services.device_inventory import device_inventory, record_device
from app.services.report_engine import snapshot_assets
from app.services.scan_service import save_inventory
from test_scan_queue_postgres import postgres
from test_inventory_export import client


def equipment():
    return DeviceObservation(device_type="switch", vendor="Example", model="S24",
                             platform="Switch OS", firmware="2.0", interfaces=[{"name": "Port 1"}])


def test_no_device_import():
    assert not any(route.path.endswith("/import-devices") for route in app.routes)
    assert "device" not in normalize(RawInventory())


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Requires PostgreSQL")
async def test_profile_only_from_full_inventory(postgres, client):
    sessions, _, _ = postgres
    base = "/api/v1/assets"
    data = equipment().model_dump()
    assert (await client.post(base + "/import-devices", json={"devices": [data]})).status_code in (404, 405)
    assert (await client.post(base, json={"hostname": "sw", "platform": "imported",
                                          "ip_address": "192.0.2.1"})).status_code == 422
    assert (await client.post(base, json={"hostname": "sw", "platform": "linux",
                                          "ip_address": "192.0.2.1", "device_profile": data})).status_code == 422
    async with sessions.begin() as db:
        asset = Asset(hostname="sw", ip_address="192.0.2.1", platform="linux", pending_discovery=True)
        db.add(asset)
        await db.flush()
        for profile, status in [("discovery", "SUCCESS"), ("software_inventory", "SUCCESS"),
                                ("full_inventory", "FAILED")]:
            await record_device(db, asset, Scan(asset_id=asset.id, profile=profile, status=status), data)
            assert asset.device_profile is None
        raw = RawInventory(device=equipment())
        raw.system.hostname = "sw"
        raw.system.platform = "linux"
        for version in ("1.0", "2.0", "2.0"):
            raw.device.firmware = version
            scan = Scan(asset_id=asset.id, profile="full_inventory", status="SUCCESS", finished_at=utcnow())
            db.add(scan)
            await db.flush()
            await save_inventory(db, scan, asset, normalize(raw, scan_id=scan.id))
        assert not asset.pending_discovery
        doc = (await device_inventory(db, asset.id))["device"]
        assert [x["firmware"] for x in doc["history"]] == ["2.0", "1.0"]
        row = (await db.execute(select(snapshot_assets()))).one()
        assert (row.platform, row.firmware, row.device_vendor) == ("Switch OS", "2.0", "Example")
    rows = (await client.get(base, params={"device_type": "switch", "q": "S24"})).json()
    assert rows["total"] == 1
    inventory = (await client.get(f"{base}/{asset.id}/inventory")).json()
    assert inventory["device"]["sections"]["interfaces"][0]["name"] == "Port 1"
