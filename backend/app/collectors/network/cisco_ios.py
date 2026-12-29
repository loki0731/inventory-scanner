"""
Коллектор для Cisco IOS / IOS-XE / NX-OS и Arista EOS.

Эти платформы используют почти идентичный диалект CLI ("show …"), поэтому
один коллектор покрывает все четыре вендорских идентификатора,
возвращаемых NetworkDetectCollector.
"""
import re

from app.domain.inventory import CollectionStatus, RawInventory
from app.normalization.device import DeviceObservation

from ._table import parse_fixed_width_table
from .base import NetworkCollector, row

_INV_RE = re.compile(
    r'NAME:\s*"(?P<name>[^"]*)"\s*,\s*DESCR:\s*"(?P<descr>[^"]*)"\s*'
    r'PID:\s*(?P<pid>\S*)\s*,\s*VID:\s*(?P<vid>\S*)\s*,\s*SN:\s*(?P<sn>\S*)',
)

_ROUTER_HINT = re.compile(r"ISR|ASR|CSR|MX\d|SRX|^ISR", re.I)
_FIREWALL_HINT = re.compile(r"ASA|Firepower|FPR", re.I)
_AP_HINT = re.compile(r"^AIR-|^C9\d{3}AX|Access Point", re.I)


def _device_type(model: str | None, descr: str) -> str:
    text = f"{model or ''} {descr}"
    if _FIREWALL_HINT.search(text):
        return "firewall"
    if _AP_HINT.search(text):
        return "access_point"
    if _ROUTER_HINT.search(text):
        return "router"
    return "switch"


class CiscoIOSCollector(NetworkCollector):
    name = "network.hardware"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system
        hardware: list = []
        chassis_pid = chassis_sn = chassis_descr = None

        try:
            inv_text = await connection.run("show inventory")
        except Exception:
            inv_text = ""
        for match in _INV_RE.finditer(inv_text):
            entry = match.groupdict()
            if chassis_pid is None and entry["pid"]:
                chassis_pid, chassis_sn, chassis_descr = entry["pid"], entry["sn"], entry["descr"]
            item = row(name=entry["name"], description=entry["descr"], pid=entry["pid"],
                       vid=entry["vid"], serial_number=entry["sn"])
            if item:
                hardware.append(item)

        firmware = None
        version_text = s.os_evidence.get("version_text", "") if s.os_evidence else ""
        version_match = re.search(r"[Vv]ersion\s+([\w.()]+)", version_text)
        if version_match:
            firmware = version_match.group(1)
        model_match = re.search(r"[Cc]isco\s+(\S+[\w-]*)\s*\(.*\)\s*processor", version_text)
        model = chassis_pid or (model_match.group(1) if model_match else None) or "unknown"

        try:
            status_text = await connection.run("show interfaces status")
        except Exception:
            status_text = ""
        interfaces = [
            r for r in (row(**fields) for fields in parse_fixed_width_table(status_text)) if r
        ][:512]

        transceivers: list = []
        try:
            optics_text = await connection.run("show interfaces transceiver")
        except Exception:
            optics_text = ""
        for fields in parse_fixed_width_table(optics_text):
            item = row(**fields)
            if item:
                transceivers.append(item)

        power_supplies: list = []
        try:
            env_text = await connection.run("show environment power")
        except Exception:
            env_text = ""
        for fields in parse_fixed_width_table(env_text):
            item = row(**fields)
            if item:
                power_supplies.append(item)

        inventory.device = DeviceObservation(
            device_type=_device_type(model, chassis_descr or ""),
            vendor="Arista" if connection.vendor == "arista_eos" else "Cisco",
            model=model, platform=s.os_name or "Cisco IOS",
            firmware=firmware, serial_number=chassis_sn,
            hardware=hardware[:512], interfaces=interfaces,
            transceivers=transceivers[:512], power_supplies=power_supplies[:512],
        )
        if hardware or interfaces:
            return CollectionStatus.SUCCESS
        return CollectionStatus.PARTIAL
