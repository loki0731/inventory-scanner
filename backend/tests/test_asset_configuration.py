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
