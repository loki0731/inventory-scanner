"""Коллектор для Huawei VRP и H3C Comware (диалекты CLI почти идентичны)."""
import re

from app.domain.inventory import CollectionStatus, RawInventory
from app.normalization.device import DeviceObservation

from ._table import parse_fixed_width_table
from .base import NetworkCollector, row

_MODEL_RE = re.compile(r"HUAWEI\s+(\S+[\w-]*)\s+uptime|H3C\s+(\S+[\w-]*)\s+uptime", re.I)
_ESN_RE = re.compile(r"ESN[^:]*:\s*(\S+)", re.I)
_FIREWALL_HINT = re.compile(r"USG|Eudemon|firewall", re.I)
_AP_HINT = re.compile(r"^AP\d|AirEngine", re.I)
_ROUTER_HINT = re.compile(r"^AR\d|NetEngine|^NE\d", re.I)


def _device_type(model: str) -> str:
    if _FIREWALL_HINT.search(model):
        return "firewall"
    if _AP_HINT.search(model):
        return "access_point"
    if _ROUTER_HINT.search(model):
        return "router"
    return "switch"


class HuaweiVRPCollector(NetworkCollector):
    name = "network.hardware"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system
        version_text = (s.os_evidence or {}).get("version_text", "")
        model_match = _MODEL_RE.search(version_text)
        model = next((g for g in (model_match.groups() if model_match else ()) if g), None) or "unknown"
        firmware_match = re.search(r"[Vv]ersion\s+([\w.()]+)", version_text)
        firmware = firmware_match.group(1) if firmware_match else None

        try:
            esn_text = await connection.run("display esn")
        except Exception:
            esn_text = ""
        esn_match = _ESN_RE.search(esn_text)
        serial_number = esn_match.group(1) if esn_match else None

        hardware: list = []
        try:
            device_text = await connection.run("display device")
        except Exception:
            device_text = ""
        for fields in parse_fixed_width_table(device_text):
            item = row(**fields)
            if item:
                hardware.append(item)

        try:
            if_text = await connection.run("display interface brief")
        except Exception:
            if_text = ""
        interfaces = [item for item in (row(**f) for f in parse_fixed_width_table(if_text)) if item][:512]

        power_supplies: list = []
        try:
            power_text = await connection.run("display power")
        except Exception:
            power_text = ""
        for fields in parse_fixed_width_table(power_text):
            item = row(**fields)
            if item:
                power_supplies.append(item)

        transceivers: list = []
        try:
            optics_text = await connection.run("display optical-module brief")
        except Exception:
            optics_text = ""
        for fields in parse_fixed_width_table(optics_text):
            item = row(**fields)
            if item:
                transceivers.append(item)

        inventory.device = DeviceObservation(
            device_type=_device_type(model), vendor="H3C" if connection.vendor == "h3c_comware" else "Huawei",
            model=model, platform=s.os_name or "Huawei VRP", firmware=firmware, serial_number=serial_number,
            hardware=hardware[:512], interfaces=interfaces,
            transceivers=transceivers[:512], power_supplies=power_supplies[:512],
        )
        return CollectionStatus.SUCCESS if hardware or interfaces else CollectionStatus.PARTIAL
