from datetime import datetime, timezone

import pytest

from app.api.assets import parse_targets
from app.scheduler.scheduler import scheduled_slot
from app.services.software_aggregation import consolidate_software


def test_expand_overlapping_subnets_and_addresses():
    assert parse_targets("10.10.10.0/30 10.10.10.2\n10.10.20.1 2001:db8::/127") == [
        "10.10.10.1", "10.10.10.2", "10.10.20.1", "2001:db8::", "2001:db8::1",
    ]
    with pytest.raises(ValueError):
        parse_targets("10.10.10.0/8")
    with pytest.raises(ValueError):
        parse_targets("10.10.10.1 invalid")


def test_schedule_uses_local_day_and_time():
    slot = datetime(2026, 12, 11, 6, 30, tzinfo=timezone.utc)
    schedule = {"weekday": 3, "time": "22:30", "timezone": "America/Los_Angeles"}
    assert scheduled_slot(schedule, slot.replace(second=15)) == slot
    assert scheduled_slot(schedule, slot.replace(minute=29)) is None
    assert scheduled_slot(schedule, slot.replace(day=12)) is None


def software(name, version, source, arch="unknown", **fields):
    return dict(name=name, version=version, source=source, ecosystem="windows", architecture=arch, **fields)


def test_consolidates_windows_observations_and_prefers_installer():
    rows = [
        software("Kaspersky Endpoint Security для Windows", "12.11.0.637", "msi"),
        software("Kaspersky Endpoint Security for Windows", "11.23.8.637", "registry", "x86"),
        software("Kaspersky Endpoint Security for Windows", "21.3.10.1001", "service", "x64"),
        software("Kaspersky Application", "21.23.8.637", "service", "x64"),
        software("Kaspersky Security Center", "14.2.0.26967", "service", "x64"),
        software("Агент администрирования Kaspersky Security Center", "14.2.0.26967", "msi"),
        software("Wazuh Agent", "4.14.1", "msi"),
        software("Wazuh Windows Agent", "v4.14.1", "filesystem", "x86"),
        software("Zabbix", "7.4.5.c525822dce0", "service", "x64"),
        software("Zabbix Agent 2 (64-bit)", "7.4.5.2400", "msi"),
    ]
    consolidated = consolidate_software(rows)
    assert {row["name"]: row["version"] for row in consolidated} == {
        "Kaspersky Endpoint Security for Windows": "12.11.0.637",
        "Kaspersky Application": "21.23.8.637",
        "Kaspersky Security Center Network Agent": "14.2.0.26967",
        "Wazuh Agent": "4.14.1",
        "Zabbix Agent 2": "7.4.5.2400",
    }
    assert [row["sources"] for row in consolidated if row["name"] == "Wazuh Agent"] == [["filesystem", "msi"]]
    assert consolidate_software(consolidated) == consolidated
    assert consolidate_software(list(reversed(rows))) == consolidated


def test_preserves_separate_installed_architectures():
    rows = [software("Example", "1", "msi", "x86"), software("Example", "2", "msi", "x64")]
    assert len(consolidate_software(rows)) == 2


def test_scan_failure_categories():
    from app.services.errors import classify_error

    assert classify_error(TimeoutError()) == "TIMEOUT"
    assert classify_error(OSError("No route to host")) == "UNREACHABLE"
    assert classify_error(RuntimeError("WSMan: Access is denied")) == "AUTH_FAILED"
    assert classify_error(ValueError("System collector returned invalid data")) == "FAILED"


def test_windows_components_are_separate_from_versioned_software():
    from app.domain.inventory import RawInventory, SoftwareItem
    from app.normalization.normalizer import normalize

    inventory = RawInventory()
    inventory.features = [{"name": "AD-Domain-Services", "state": "Installed"}]
    inventory.software = [
        SoftwareItem("Active Directory Domain Services", "unknown", source="windows_feature"),
        SoftwareItem("OpenSSH.Client", "0.0.1.0", source="windows_capability"),
        SoftwareItem("InputApp", "1000.17763.6054.0", source="appx"),
        SoftwareItem("Microsoft.WindowsTerminal", "1.20", source="appx"),
        SoftwareItem("OpenSSH for Windows", "9.5.5.4", source="service"),
    ]
    payload = normalize(inventory)
    assert [row["name"] for row in payload["software"]] == ["Microsoft.WindowsTerminal", "OpenSSH for Windows"]
    assert payload["features"] == inventory.features
    legacy = [
        {"name": item.name, "version": item.version, "source": item.source, "ecosystem": "windows"}
        for item in inventory.software
    ]
    assert [item["name"] for item in consolidate_software(legacy)] == ["Microsoft.WindowsTerminal", "OpenSSH for Windows"]


@pytest.mark.asyncio
async def test_network_interfaces_in_host_inventory():
    from app.collectors.linux.system import LinuxSystemCollector
    from app.collectors.windows.system import WindowsSystemCollector
    from app.domain.inventory import RawInventory
    from app.normalization.normalizer import normalize

    class Connection:
        def __init__(self, response):
            self.response = response

        async def run(self, command):
            return self.response

    linux = RawInventory()
    await LinuxSystemCollector().collect(Connection(
        '__HOST__\nhost\n__NETWORK__\n'
        '[{"ifname":"lo","flags":["LOOPBACK"]},{"ifname":"eth0","address":"00:00:5e:00:53:01",'
        '"addr_info":[{"local":"192.0.2.1","prefixlen":24},{"local":"2001:db8::1","prefixlen":64}]}]'
    ), linux)
    assert normalize(linux)["network"]["interfaces"] == [{
        "name": "eth0", "mac": "00:00:5e:00:53:01", "addresses": ["192.0.2.1/24", "2001:db8::1/64"],
    }]
    windows = RawInventory()
    await WindowsSystemCollector().collect(Connection(
        '{"Hostname":"host","Interfaces":[{"name":"Ethernet","mac":"00-00-5E-00-53-01","addresses":["192.0.2.2/24"]}]}'
    ), windows)
    assert normalize(windows)["network"]["interfaces"][0]["addresses"] == ["192.0.2.2/24"]
