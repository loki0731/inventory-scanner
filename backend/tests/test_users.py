"""User account collection and host inventory lifecycle."""
import asyncio
import json

import pytest
from sqlalchemy import select

from app.collectors.linux.users import LinuxUsersCollector
from app.collectors.windows.users import WindowsUsersCollector
from app.db.models import InventorySnapshot, Scan
from app.domain.inventory import CollectionStatus, UserAccount, RawInventory
from app.normalization.normalizer import fingerprint, normalize
from app.services import scan_queue, scan_service
from app.services.inventory_merge import merge_raw_inventory
from test_inventory_export import client, requires_postgres
from test_scan_queue_postgres import add_asset, postgres


class FixtureConnection:
    def __init__(self, response):
        self.response = response
        self.commands = []

    async def run(self, command):
        self.commands.append(command)
        return self.response


@pytest.mark.asyncio
async def test_linux_users_with_partial_data():
    raw = RawInventory()
    connection = FixtureConnection(
        "local:root:0:0:/bin/bash\nmalformed\nlocal:svc:1000:1000:/usr/sbin/nologin\n"
        "domain:analyst@example.org:20000:20000:/bin/bash\n"
        "domain:analyst@example.org:20000:20000:/bin/bash\ndomain:root:0:0:/bin/bash\n"
    )
    status = await scan_service._run_collector(LinuxUsersCollector(), connection, raw)
    assert status == CollectionStatus.PARTIAL
    assert raw.coverage["users"]["observations"] == 3
    assert normalize(raw)["users"]["items"] == [
        {"name": "analyst@example.org", "account_type": "domain", "uid": 20000, "gid": 20000, "shell": "/bin/bash"},
        {"name": "root", "account_type": "local", "uid": 0, "gid": 0, "shell": "/bin/bash"},
        {"name": "svc", "account_type": "local", "uid": 1000, "gid": 1000, "shell": "/usr/sbin/nologin"},
    ]


@pytest.mark.asyncio
async def test_windows_users_merge_and_fingerprint():
    raw, another = RawInventory(), RawInventory()
    user = {"name": "example", "account_type": "local", "sid": "S-1-5-21-9-1001", "enabled": False}
    domain_user = {"name": r"EXAMPLE\example", "account_type": "domain", "sid": "S-1-5-21-10-1001"}
    connection = FixtureConnection(json.dumps({"partial": False, "items": [{**user, "password": "discard"}, domain_user]}))
    assert await scan_service._run_collector(WindowsUsersCollector(), connection, raw) == CollectionStatus.SUCCESS
    another.users.extend([UserAccount.model_validate(user), UserAccount.model_validate(domain_user)])
    merge_raw_inventory(raw, another)
    assert normalize(raw)["users"]["items"] == [user, domain_user]
    baseline = normalize(raw)
    raw.users.reverse()
    assert fingerprint(normalize(raw)) == fingerprint(baseline)
    raw.users.pop()
    assert fingerprint(normalize(raw)) != fingerprint(baseline)


@pytest.mark.asyncio
@pytest.mark.parametrize("software_only", [False, True])
async def test_only_full_inventory_calls_user_collectors(monkeypatch, software_only):
    called = []

    async def run(collector, _connection, raw):
        called.append(collector.name)
        raw.system.os_vendor = "ubuntu"
        return CollectionStatus.SUCCESS

    monkeypatch.setattr(scan_service, "_run_collector", run)
    await scan_service._collect_linux(None, RawInventory(), software_only=software_only)
    await scan_service._collect_windows(None, RawInventory(), software_only=software_only)
    assert ("linux.users" in called) is not software_only
    assert ("windows.users" in called) is not software_only
    assert {"windows.registry", "windows.msi", "windows.appx", "windows.user_app"} <= set(called)
    assert {"windows.filesystem", "windows.winget", "windows.chocolatey", "windows.scoop"}.isdisjoint(called)


@requires_postgres
async def test_saved_users_in_inventory_and_json_export(client, postgres, monkeypatch):
    asset = await add_asset(postgres[0])
    path = f"/api/v1/assets/{asset}/inventory"
    assert "users" not in (await client.get(path)).json()

    async def run_scan(status=None, users=(), profile="full_inventory"):
        raw = RawInventory(users=list(users))
        if status:
            raw.coverage["users"] = {"status": status, "collector": "windows.users"}
        scan_id = await scan_queue.create_scan(asset)
        async with postgres[0].begin() as db:
            scan = await db.get(Scan, scan_id)
            scan.profile = profile

        async def collect(scan_id, _asset, started):
            return scan_queue.ScanResult("SUCCESS", payload=normalize(raw, scan_id=scan_id, started_at=started))

        monkeypatch.setattr(scan_queue, "collect_scan", collect)
        assert await scan_queue.process_next_scan(asyncio.Event())
        response = await client.get(path)
        assert response.status_code == 200
        return response.json()["users"]

    user = UserAccount(name="example", sid="S-1-5-21-9-1001", enabled=True)
    first = await run_scan(CollectionStatus.SUCCESS, [user])
    assert first["collected_at"] and first["items"] == [user.model_dump(exclude_none=True)]
    assert (await client.get(f"/api/v1/exports/assets/{asset}.json")).json()["users"] == first

    async with postgres[0].begin() as db:
        snapshot = await db.scalar(select(InventorySnapshot).where(InventorySnapshot.asset_id == asset))
        legacy = dict(snapshot.payload)
        legacy_users = legacy.pop("users")
        legacy["local_users"] = {
            **legacy_users,
            "items": [{key: value for key, value in item.items() if key != "account_type"} for item in legacy_users["items"]],
        }
        snapshot.payload = legacy
    legacy_response = (await client.get(path)).json()
    assert legacy_response["users"] == first and "local_users" not in legacy_response

    assert await run_scan(profile="software_inventory") == first
    outage = await run_scan(CollectionStatus.UNAVAILABLE)
    assert outage == {**first, "status": "UNAVAILABLE", "retained": True}
    domain_user = UserAccount(name=r"EXAMPLE\analyst", account_type="domain", sid="S-1-5-21-10-1002")
    partial = await run_scan(CollectionStatus.PARTIAL, [domain_user])
    assert partial["retained"] is True
    assert partial["items"] == [user.model_dump(exclude_none=True), domain_user.model_dump(exclude_none=True)]
    empty = await run_scan(CollectionStatus.EMPTY)
    assert empty["items"] == [] and empty["collected_at"] > first["collected_at"]
