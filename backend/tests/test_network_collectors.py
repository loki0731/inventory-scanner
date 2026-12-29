"""
Юнит-тесты парсинга для коллекторов сетевого оборудования.

Реального SSH здесь нет: подставляется FakeConnection, отвечающая на
команды заранее заготовленным текстом (как если бы это был настоящий CLI
Cisco/MikroTik/...). Это проверяет логику детекта вендора и парсеров
show-команд независимо от транспорта (NetworkSSHConnection).
"""
import pytest

from app.collectors.network import pick_network_collector
from app.collectors.network.cisco_ios import CiscoIOSCollector
from app.collectors.network.detect import NetworkDetectCollector
from app.collectors.network.mikrotik_routeros import MikrotikRouterOSCollector
from app.domain.inventory import CollectionStatus, RawInventory

CISCO_SHOW_VERSION = """
Cisco IOS Software, C3750E Software (C3750E-UNIVERSALK9-M), Version 15.2(4)E10, RELEASE SOFTWARE (fc3)
Technical Support: http://www.cisco.com/techsupport
Copyright (c) 1986-2019 by Cisco Systems, Inc.
ROM: Bootstrap program is C3750E boot loader
switch1 uptime is 10 weeks, 2 days, 3 hours, 4 minutes
"""

CISCO_SHOW_INVENTORY = """
NAME: "1", DESCR: "WS-C3750X-24P-S"
PID: WS-C3750X-24P-S    , VID: V07  , SN: FDO1234A1BC

NAME: "StackPort1/1", DESCR: "StackPort1/1"
PID: STACK-T1-50CM      , VID: V02  , SN: LCC1234D5EF
"""

CISCO_SHOW_INTERFACES_STATUS = """
Port      Name               Status       Vlan       Duplex  Speed Type
Gi1/0/1                      connected    10           a-full  a-100 10/100/1000BaseTX
Gi1/0/2                      notconnect   1            auto    auto  10/100/1000BaseTX
"""

MIKROTIK_ROUTERBOARD = """
       routerboard: yes
             model: RB5009UG+S+
     serial-number: HE912345678
   current-firmware: 7.12
"""

MIKROTIK_RESOURCE = """
                  version: 7.12 (stable)
                      cpu: ARM64
                cpu-count: 4
             total-memory: 1024.0MiB
          total-hdd-space: 128.0MiB
                board-name: RB5009UG+S+
"""

MIKROTIK_INTERFACES = """
Flags: D - dynamic, X - disabled, R - running, S - slave
 #     NAME                 TYPE       ACTUAL-MTU  L2MTU
 0  R  ether1               ether             1500   1598
 1     ether2               ether             1500   1598
"""


class FakeConnection:
    def __init__(self, responses: dict[str, str], hostname: str = "device1"):
        self.responses = responses
        self.hostname = hostname
        self.vendor = None

    async def run(self, command: str) -> str:
        return self.responses.get(command, "% Invalid input detected")

    async def disable_paging(self, command: str) -> None:
        return None


@pytest.mark.asyncio
async def test_detect_identifies_cisco_ios():
    connection = FakeConnection({"show version": CISCO_SHOW_VERSION}, hostname="switch1")
    raw = RawInventory()
    status = await NetworkDetectCollector().collect(connection, raw)
    assert status == CollectionStatus.SUCCESS
    assert connection.vendor == "cisco_ios"
    assert raw.system.platform == "network"
    assert raw.system.hostname == "switch1"
    assert raw.system.os_vendor == "cisco_ios"
    assert "15.2(4)E10" in (raw.system.os_version or "")


@pytest.mark.asyncio
async def test_detect_falls_back_to_generic_for_unknown_cli():
    connection = FakeConnection({}, hostname="box1")
    raw = RawInventory()
    status = await NetworkDetectCollector().collect(connection, raw)
    assert status == CollectionStatus.PARTIAL
    assert connection.vendor == "generic"


@pytest.mark.asyncio
async def test_cisco_ios_collector_builds_device_observation():
    connection = FakeConnection({
        "show version": CISCO_SHOW_VERSION,
        "show inventory": CISCO_SHOW_INVENTORY,
        "show interfaces status": CISCO_SHOW_INTERFACES_STATUS,
    }, hostname="switch1")
    raw = RawInventory()
    await NetworkDetectCollector().collect(connection, raw)
    assert connection.vendor == "cisco_ios"

    collector = pick_network_collector(connection.vendor)
    assert isinstance(collector, CiscoIOSCollector)
    status = await collector.collect(connection, raw)

    assert status == CollectionStatus.SUCCESS
    assert raw.device is not None
    assert raw.device.vendor == "Cisco"
    assert raw.device.model == "WS-C3750X-24P-S"
    assert raw.device.serial_number == "FDO1234A1BC"
    assert raw.device.device_type == "switch"
    assert any(row.get("serial_number") == "LCC1234D5EF" for row in raw.device.hardware)
    assert any(row.get("status") == "connected" for row in raw.device.interfaces)


@pytest.mark.asyncio
async def test_mikrotik_collector_builds_device_observation():
    connection = FakeConnection({
        "/system routerboard print": MIKROTIK_ROUTERBOARD,
        "/system resource print": MIKROTIK_RESOURCE,
        "/interface print": MIKROTIK_INTERFACES,
    }, hostname="router1")
    raw = RawInventory()
    collector = MikrotikRouterOSCollector()
    connection.vendor = "mikrotik_routeros"
    status = await collector.collect(connection, raw)

    assert status == CollectionStatus.SUCCESS
    assert raw.device is not None
    assert raw.device.vendor == "MikroTik"
    assert raw.device.model == "RB5009UG+S+"
    assert raw.device.serial_number == "HE912345678"
    assert raw.device.firmware == "7.12"
    assert any(row.get("name") == "ether1" for row in raw.device.interfaces)
