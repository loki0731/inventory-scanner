from datetime import datetime, timezone

import pytest

from app.api.assets import parse_targets
from app.domain.software_policy import other_software_reason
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


@pytest.mark.parametrize(("name", "version", "installer_name", "installer_version"), [
    ("7-Zip", "8.0.0", "7-Zip 8.0.0", "8.0.0"),
    ("7-Zip", "25.01", "7-Zip 25.01 (x64 edition)", "25.01.00.0"),
    ("7-Zip", "15.11 beta", "7-Zip 15.11 beta (x64)", "15.11"),
    ("VeraCrypt", "1.26.31", "VeraCrypt (v1.26.31)", "1.26.31"),
])
def test_merges_matching_version_suffix_and_keeps_source_values(name, version, installer_name, installer_version):
    registry = software(installer_name, installer_version, "registry", raw_name=installer_name,
                        raw_version=installer_version, evidence={"credential_id": 3})
    rows = [software(name, version, "filesystem", "x64"), registry]
    merged, = consolidate_software(rows)
    assert (merged["name"], merged["version"], merged["architecture"]) == (name, installer_version, "x64")
    assert merged["sources"] == ["filesystem", "registry"]
    assert [(item["name"], item["version"]) for item in merged["observations"]] == [
        (installer_name, installer_version), (name, version),
    ]
    assert merged["observations"][0]["evidence"] == {"credential_id": 3}
    assert consolidate_software([merged]) == [merged]


def test_keeps_distinct_installer_releases_and_product_name_numbers():
    rows = [
        software("Example Runtime - 8.0.34 (x64)", "8.0.34", "registry"),
        software("Example Runtime - 9.0.23 (x64)", "9.0.23", "registry"),
        software("Example Runtime", "v9.0.23.0", "filesystem", "x64"),
        software("Example Runtime 10.0", "10.1", "registry"),
        software("Zabbix Agent 2", "7.4.5", "msi"),
    ]
    assert [(row["name"], row["version"], row["sources"]) for row in consolidate_software(rows)] == [
        ("Example Runtime", "8.0.34", ["registry"]),
        ("Example Runtime", "9.0.23", ["filesystem", "registry"]),
        ("Example Runtime 10.0", "10.1", ["registry"]),
        ("Zabbix Agent 2", "7.4.5", ["msi"]),
    ]



def test_keeps_mismatched_component_versions_in_their_application():
    rows = [
        software("Kaspersky Endpoint Security для Windows", "14.2.0.536", "msi"),
        software("Kaspersky Endpoint Security для Windows", "14.2.0.536", "registry", "x86"),
        software("Kaspersky Endpoint Security for Windows", "11.27.6.536", "registry", "x86"),
        software("Kaspersky Application", "21.27.6.536", "filesystem", "x86", evidence={
            "path": r"C:\Program Files (x86)\Kaspersky Lab\KES.14.2.0\x64\avp.exe",
        }),
    ]
    row, = consolidate_software(rows)
    assert row["name"] == "Kaspersky Endpoint Security for Windows"
    assert row["version"] == "14.2.0.536"
    assert row["sources"] == ["filesystem", "msi", "registry"]
    assert {observation["version"] for observation in row["observations"]} == {
        "14.2.0.536", "11.27.6.536", "21.27.6.536",
    }


def test_consolidates_1c_names_and_retains_each_installed_release():
    rows = [
        software("1C:Enterprise 8 (x86-64)", "unknown", "msi", observations=[
            {"version": "8.3.10.2299", "evidence": {"credential_id": 1}},
            {"version": "8.3.26.1521", "evidence": {"credential_id": 2}},
        ]),
        software("1C:Предприятие 8 (x86-64) (8.3.10.2299)", "8.3.10.2299", "registry"),
        software("1С:Предприятие 8 (x86-64) (8.3.26.1521)", "8.3.26.1521", "registry"),
        software("1C:Enterprise 8.3", "8.3.10.2299", "filesystem", "x64"),
    ]
    first, second = consolidate_software(rows)
    assert [(row["name"], row["version"], row["architecture"]) for row in (first, second)] == [
        ("1С:Предприятие 8", "8.3.10.2299", "x64"),
        ("1С:Предприятие 8", "8.3.26.1521", "x64"),
    ]
    assert first["sources"] == ["filesystem", "msi", "registry"]
    assert second["sources"] == ["msi", "registry"]
    assert [row["observations"][0]["evidence"]["credential_id"] for row in (first, second)] == [1, 2]
    assert all(not other_software_reason(row) for row in (first, second))


def test_distinguishes_applications_from_bundled_components():
    rows = [
        software("ACE commandline tool", "2.6", "filesystem", evidence={
            "path": r"C:\Program Files (x86)\Total Commander\Plugins\arc\Ace.exe",
        }),
        software("Geek Uninstaller", "1.0", "filesystem", evidence={
            "path": r"C:\Program Files (x86)\Total Commander\Utilites\GeekUninstaller\geek.exe",
        }),
        software("Oracle VM VirtualBox 7.0.18", "7.0.18", "msi"),
        software("Oracle VirtualBox", "7.0.18.162988", "service"),
        software("VirtualBox Extension Pack", "7.0.18", "registry"),
        software("VirtualBox Internal Package", "7.0.18", "msi"),
        software("VirtualBox Internal Package", "7.0.18", "registry", evidence={
            "raw_record": {"ParentDisplayName": "Oracle VirtualBox"},
        }),
        software("Microsoft Visual C++ 2015-2022 Redistributable", "14.42", "msi"),
        software("AD2F1837.HPSystemInformation", "8.10.53.0", "appx"),
        software("HP Scan Twain", "52.1.1193.0", "registry"),
        software("Microsoft.HEVCVideoExtension", "2.4", "appx"),
        software("Microsoft.WindowsTerminal", "1.20", "appx"),
        software("GLPI Agent 1.15", "1.15", "registry"),
    ]
    by_name = {row["name"]: row for row in consolidate_software(rows)}
    assert {name for name, row in by_name.items() if not other_software_reason(row)} == {
        "Geek Uninstaller", "Oracle VirtualBox", "Microsoft.WindowsTerminal", "GLPI Agent",
    }
    assert by_name["Oracle VirtualBox"]["sources"] == ["msi", "service"]
    assert other_software_reason(by_name["VirtualBox Internal Package"]) == "Installed component of Oracle VirtualBox"
    assert other_software_reason(by_name["ACE commandline tool"]) == "Executable in a component directory"



def test_consolidates_application_names_from_admin216_inventory():
    rows = [
        software("Lightshot-5.5.0.7", "5.5.0.7", "registry", "x86"),
        software("Lightshot", "5.5.0.4", "filesystem", "x86"),
        software("Microsoft Office Professional Plus 2016", "16.0.4266.1001", "msi"),
        software("Microsoft Office Professional Plus 2016", "16.0.4266.1001", "registry",
                 evidence={"raw_record": {"SystemComponent": 1}}),
        software("Microsoft Office профессиональный плюс 2016", "16.0.4266.1001", "registry"),
        software("com.notion.app.desktop.notion", "7.40.0.0", "appx"),
    ]
    apps = consolidate_software(rows)
    assert [(row["name"], row["version"]) for row in apps] == [
        ("Lightshot", "5.5.0.7"), ("Microsoft Office Professional Plus 2016", "16.0.4266.1001"),
        ("Notion", "7.40.0.0"),
    ]
    assert all(not other_software_reason(row) for row in apps)
    assert len(apps[1]["observations"]) == 3


def test_uses_bundle_evidence_only_when_parent_install_is_present():
    component = software("End Point Security R80", "868910003", "filesystem", "x86", evidence={
        "path": r"C:\Program Files (x86)\CheckPoint\Endpoint Connect\Watchdog\EPWD.exe",
    })
    by_itself, = consolidate_software([component])
    assert by_itself["name"] == "End Point Security R80"
    combined, = consolidate_software([component, software("Check Point VPN", "98.61.6123", "msi")])
    assert combined["name"] == "Check Point VPN"
    assert combined["sources"] == ["filesystem", "msi"]


def test_uses_explicit_visual_cpp_architectures_from_installer_names():
    rows = [
        software("Microsoft Visual C++ 2008 Redistributable - x64 9.0.30729.6161", "9.0.30729.6161", "registry"),
        software("Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161", "9.0.30729.6161", "registry"),
        software("Microsoft Visual C++ 2010 x64 Redistributable - 10.0.40219", "10.0.40219", "registry", "x86"),
        software("Microsoft Visual C++ 2010 x86 Redistributable - 10.0.40219", "10.0.40219", "registry", "x86"),
    ]
    assert [(row["name"], row["architecture"]) for row in consolidate_software(rows)] == [
        ("Microsoft Visual C++ 2008 Redistributable", "x64"),
        ("Microsoft Visual C++ 2008 Redistributable", "x86"),
        ("Microsoft Visual C++ 2010 Redistributable", "x64"),
        ("Microsoft Visual C++ 2010 Redistributable", "x86"),
    ]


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


async def test_portable_file_coverage_and_configured_path():
    import base64
    import json
    import re
    from app.collectors.windows.filesystem import WindowsFilesystemCollector
    from app.domain.inventory import CollectionStatus, RawInventory

    path = r"C:\Tools\VNC\vncviewer.exe"

    class Connection:
        async def run(self, command):
            encoded = re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", command)[1]
            assert json.loads(base64.b64decode(encoded)) == [path]
            return json.dumps({
                "software": [{"ProductName": "VNC Viewer", "Path": path, "ProductVersion": "1.0"}],
                "paths": [{"path": path, "status": "SUCCESS", "entries": 1, "errors": 0}],
            })

    inventory = RawInventory(portable_paths=[path])
    assert await WindowsFilesystemCollector().collect(Connection(), inventory) == CollectionStatus.PARTIAL
    assert inventory.software[0].name == "VNC Viewer"
    assert inventory.coverage["filesystem"]["paths"][0]["path"] == path


async def test_removable_storage_is_reported_but_not_inventoried():
    import json
    from app.collectors.windows.filesystem import WindowsFilesystemCollector
    from app.domain.inventory import RawInventory
    from app.normalization.normalizer import normalize

    devices = [
        {"name": "C:", "type": "Fixed", "bus": "NVMe", "removable": False, "software_scan": True},
        {"name": "E:", "type": "USB", "bus": "USB", "removable": True, "software_scan": False},
    ]

    class Connection:
        async def run(self, command):
            assert "Get-Disk" in command
            assert "Get-PSDrive" not in command
            return json.dumps({
                "software": [
                    {"ProductName": "Internal app", "Path": r"C:\Tools\main.exe", "ProductVersion": "1.0"},
                    {"ProductName": "Flash app", "Path": r"e:\Tools\main.exe", "ProductVersion": "1.0"},
                ],
                "storage_devices": devices,
            })

    inventory = RawInventory()
    await WindowsFilesystemCollector().collect(Connection(), inventory)
    snapshot = normalize(inventory)
    assert snapshot["storage"]["devices"] == devices
    assert [row["name"] for row in snapshot["software"]] == ["Internal app"]


async def test_installed_user_application_requires_shortcut_and_local_appdata():
    import json
    from app.collectors.windows.user_apps import WindowsUserAppsCollector
    from app.domain.inventory import CollectionStatus, RawInventory
    from app.domain.software_policy import WINDOWS_APPLICATION_SOURCES
    from app.normalization.normalizer import normalize
    from app.services.software_aggregation import consolidate_software

    profile = r"C:\Users\analyst"
    shortcut = profile + r"\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Notion.lnk"
    record = {
        "ProductName": "Notion", "Version": "4.0", "Publisher": "Notion Labs",
        "Path": profile + r"\AppData\Local\Programs\Notion\Notion.exe",
        "Shortcut": shortcut, "Profile": profile,
    }

    class Connection:
        async def run(self, command):
            assert "Win32_UserProfile" in command
            assert "CreateShortcut" in command
            assert "Test-LocalStoragePath" in command
            return json.dumps([record,
                {**record, "ProductName": "USB", "Path": r"G:\Tool.exe"},
                {**record, "ProductName": "Installer", "Path": profile + r"\AppData\Local\BAS-W\BasWSetup_x64.exe"},
                {**record, "ProductName": "No shortcut", "Shortcut": ""},
            ])

    inventory = RawInventory(application_sources=WINDOWS_APPLICATION_SOURCES)
    assert await WindowsUserAppsCollector().collect(Connection(), inventory) == CollectionStatus.PARTIAL
    result = consolidate_software(normalize(inventory)["software"])
    assert [row["name"] for row in result] == ["Notion"]
    assert result[0]["sources"] == ["user_app"]


async def test_connection_timeout_has_exact_stage(monkeypatch):
    from app.db.models import Asset, Credential
    from app.services import connection_check

    class Connection:
        port = 22

        async def connect(self):
            raise TimeoutError()

        async def close(self):
            pass

    async def open_tcp(*_):
        pass

    monkeypatch.setattr(connection_check, "_create_ssh", lambda *_: Connection())
    monkeypatch.setattr(connection_check, "_open_tcp", open_tcp)
    result = await connection_check.check_connection(
        Asset(ip_address="192.0.2.1", platform="linux"), Credential(id=1), secret="fixture",
    )
    assert [(step["stage"], step["status"]) for step in result["stages"]] == [
        ("connection", "SUCCESS"), ("authentication", "TIMEOUT"), ("command", "SKIPPED"), ("parse", "SKIPPED"),
    ]
