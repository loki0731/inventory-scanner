"""Коллектор для MikroTik RouterOS."""
import re

from app.domain.inventory import CollectionStatus, RawInventory
from app.normalization.device import DeviceObservation

from ._table import parse_fixed_width_table
from .base import NetworkCollector, row

_KV_RE = re.compile(r"^\s*([\w\-]+):\s*(.+?)\s*$")
# "/interface print" пишет флаги (D/X/R/S) отдельной колонкой перед именем —
# затираем её пробелами (не удаляя!), чтобы не съехали символьные
# позиции остальных колонок, нарезаемых по заголовку таблицы.
_FLAG_COL_RE = re.compile(r"^(\s*\d+)(\s+)([A-Za-z]{0,4})(\s+)")

_SWITCH_HINT = re.compile(r"CRS|CSS", re.I)
_AP_HINT = re.compile(r"hAP|wAP|cAP|SXT|LHG|mANT", re.I)


def _kv(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        match = _KV_RE.match(line)
        if match:
            result[match.group(1)] = match.group(2)
    return result


def _device_type(board_name: str) -> str:
    if _SWITCH_HINT.search(board_name):
        return "switch"
    if _AP_HINT.search(board_name):
        return "access_point"
    return "router"


def _blank_out_flags(match: re.Match) -> str:
    # Заменяем буквы флагов пробелами той же длины, чтобы не сдвинуть
    # позиции остальных колонок — parse_fixed_width_table режет строки по
    # символьным смещениям, взятым из строки заголовка.
    index, gap, flags, trailing = match.group(1), match.group(2), match.group(3), match.group(4)
    return f"{index}{gap}{' ' * len(flags)}{trailing}"


def _strip_flag_column(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.strip().lower().startswith("flags:"):
            continue
        lines.append(_FLAG_COL_RE.sub(_blank_out_flags, line))
    return "\n".join(lines)


class MikrotikRouterOSCollector(NetworkCollector):
    name = "network.hardware"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system

        try:
            board_text = await connection.run("/system routerboard print")
        except Exception:
            board_text = ""
        board = _kv(board_text)
        model = board.get("model", "unknown")
        serial_number = board.get("serial-number")
        firmware = board.get("current-firmware")

        try:
            resource_text = await connection.run("/system resource print")
        except Exception:
            resource_text = ""
        resource = _kv(resource_text)
        board_name = resource.get("board-name", model)
        hardware_row = row(
            board_name=board_name, cpu=resource.get("cpu"), cpu_count=resource.get("cpu-count"),
            total_memory=resource.get("total-memory"), total_hdd_space=resource.get("total-hdd-space"),
            architecture=resource.get("architecture-name"),
        )
        hardware = [hardware_row] if hardware_row else []

        try:
            if_text = await connection.run("/interface print")
        except Exception:
            if_text = ""
        interfaces = [
            item for item in (row(**f) for f in parse_fixed_width_table(_strip_flag_column(if_text))) if item
        ][:512]

        inventory.device = DeviceObservation(
            device_type=_device_type(board_name), vendor="MikroTik", model=model,
            platform=s.os_name or "MikroTik RouterOS", firmware=firmware, serial_number=serial_number,
            hardware=hardware, interfaces=interfaces,
        )
        return CollectionStatus.SUCCESS if hardware or interfaces else CollectionStatus.PARTIAL
