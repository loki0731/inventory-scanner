"""Коллектор для Juniper Junos."""
import re

from app.domain.inventory import CollectionStatus, RawInventory
from app.normalization.device import DeviceObservation

from ._table import parse_fixed_width_table
from .base import NetworkCollector, row

_MODEL_RE = re.compile(r"Model:\s*(\S+)", re.I)
_SERIAL_TOKEN_RE = re.compile(r"[A-Z0-9]{6,}")
_FIREWALL_HINT = re.compile(r"srx", re.I)
_ROUTER_HINT = re.compile(r"^mx|^m\d|^t\d|^ptx|^acx", re.I)
_AP_HINT = re.compile(r"^ap\d", re.I)


def _device_type(model: str) -> str:
    if _FIREWALL_HINT.search(model):
        return "firewall"
    if _AP_HINT.search(model):
        return "access_point"
    if _ROUTER_HINT.search(model):
        return "router"
    return "switch"


def _hardware_rows(text: str) -> tuple[list[dict], str | None]:
    rows, chassis_serial = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith(("item", "hardware inventory")):
            continue
        cells = [cell for cell in re.split(r" {2,}", stripped) if cell]
        if not cells:
            continue
        name = cells[0]
        description = cells[-1] if len(cells) > 1 and cells[-1] != name else None
        serial = next((cell for cell in cells[1:-1] if _SERIAL_TOKEN_RE.fullmatch(cell)), None)
        if name.lower() == "chassis" and serial:
            chassis_serial = serial
        entry = row(name=name, serial_number=serial, description=description)
        if entry:
            rows.append(entry)
    return rows, chassis_serial


class JuniperJunosCollector(NetworkCollector):
    name = "network.hardware"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system
        version_text = (s.os_evidence or {}).get("version_text", "")
        model_match = _MODEL_RE.search(version_text)
        model = model_match.group(1) if model_match else "unknown"
        firmware_match = re.search(r"[Jj]unos:\s*([\w.R\-]+)", version_text)
        firmware = firmware_match.group(1) if firmware_match else None

        try:
            hw_text = await connection.run("show chassis hardware")
        except Exception:
            hw_text = ""
        hardware, serial_number = _hardware_rows(hw_text)

        try:
            if_text = await connection.run("show interfaces terse")
        except Exception:
            if_text = ""
        interfaces = [item for item in (row(**f) for f in parse_fixed_width_table(if_text)) if item][:512]

        power_supplies: list = []
        try:
            env_text = await connection.run("show chassis environment")
        except Exception:
            env_text = ""
        for fields in parse_fixed_width_table(env_text):
            item = row(**fields)
            if item:
                power_supplies.append(item)

        inventory.device = DeviceObservation(
            device_type=_device_type(model), vendor="Juniper", model=model,
            platform=s.os_name or "Juniper Junos", firmware=firmware, serial_number=serial_number,
            hardware=hardware[:512], interfaces=interfaces, power_supplies=power_supplies[:512],
        )
        return CollectionStatus.SUCCESS if hardware or interfaces else CollectionStatus.PARTIAL
