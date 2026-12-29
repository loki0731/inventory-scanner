"""
Определение вендора и платформы сетевого оборудования.

Выполняется первым после установления SSH-сессии: приглашение CLI уже дало
нам hostname (NetworkSSHConnection.connect), а здесь по тексту "show
version"/"display version"/… определяется вендор, чтобы scan_service мог
выбрать подходящий вендор-специфичный коллектор аппаратной части.

Подход — зондирование: отправляем команду, которую понимает семейство ОС,
и проверяем сигнатуру в ответе. Неизвестная команда на другой платформе
обычно просто возвращает текст ошибки CLI (а не бросает исключение), это
нормальный путь, а не сбой.
"""
import re

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory

# (vendor_id, команда для зонда, regex-сигнатура в ответе, regex версии)
_PROBES: tuple[tuple[str, str, re.Pattern, re.Pattern | None], ...] = (
    ("cisco_nxos", "show version", re.compile(r"NX-OS|Nexus", re.I),
     re.compile(r"NXOS: version\s+([\w.()]+)|system:\s+version\s+([\w.()]+)", re.I)),
    ("arista_eos", "show version", re.compile(r"Arista", re.I),
     re.compile(r"Software image version:\s*([\w.()]+)", re.I)),
    ("cisco_ios", "show version", re.compile(r"Cisco IOS|IOS-XE|IOS Software|Cisco Internetwork", re.I),
     re.compile(r"[Vv]ersion\s+([\w.()]+)")),
    ("juniper_junos", "show version", re.compile(r"JUNOS|Junos:", re.I),
     re.compile(r"[Jj]unos:\s*([\w.R\-]+)")),
    ("huawei_vrp", "display version", re.compile(r"Huawei|VRP \(R\)|VRP software", re.I),
     re.compile(r"VRP.*[Vv]ersion\s+([\w.()]+)")),
    ("h3c_comware", "display version", re.compile(r"H3C Comware", re.I),
     re.compile(r"Comware Software,\s*[Vv]ersion\s+([\w.()]+)")),
    ("mikrotik_routeros", "/system resource print", re.compile(r"board-name|routeros|version:", re.I),
     re.compile(r"version:\s*([\w.]+)")),
)

_UNRECOGNIZED_RE = re.compile(
    r"% ?[Uu]nknown command|% ?[Ii]nvalid input|[Uu]nrecognized command|bad command|syntax error",
)

# Отправляются вслепую до распознавания вендора, чтобы длинный вывод команд
# инвентаризации (show inventory/interfaces и т.п.) не рвался "--More--" на
# платформах, где постраничный вывод включён по умолчанию. Ответ не
# проверяется — на "чужой" платформе это просто ещё одна строка с ошибкой
# CLI, которая игнорируется NetworkSSHConnection.run().
_DISABLE_PAGING = (
    "terminal length 0",          # Cisco IOS/IOS-XE/NX-OS, Arista EOS
    "screen-length 0 temporary",  # Huawei VRP / H3C Comware
    "set cli screen-length 0",    # Juniper Junos
)


class NetworkDetectCollector(Collector):
    name = "network.detect"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system
        s.platform = "network"
        s.hostname = connection.hostname or s.hostname
        s.fqdn = s.hostname

        for command in _DISABLE_PAGING:
            await connection.disable_paging(command)

        evidence: dict[str, str] = {}
        vendor = version = None
        for vendor_id, probe, signature, version_re in _PROBES:
            try:
                output = await connection.run(probe)
            except Exception:
                continue
            if not output or _UNRECOGNIZED_RE.search(output[:200]):
                continue
            if signature.search(output):
                vendor = vendor_id
                evidence["probe_command"] = probe
                evidence["version_text"] = output[:4000]
                if version_re:
                    match = version_re.search(output)
                    version = next((g for g in (match.groups() if match else ()) if g), None)
                break

        connection.vendor = vendor or "generic"
        s.os_vendor = vendor or "unknown"
        s.os_name = _DISPLAY_NAMES.get(vendor, "Network device")
        s.os_version = version
        s.os_evidence = evidence

        if not s.hostname:
            return CollectionStatus.FAILED
        return CollectionStatus.SUCCESS if vendor else CollectionStatus.PARTIAL


_DISPLAY_NAMES = {
    "cisco_ios": "Cisco IOS", "cisco_nxos": "Cisco NX-OS", "arista_eos": "Arista EOS",
    "juniper_junos": "Juniper Junos", "huawei_vrp": "Huawei VRP", "h3c_comware": "H3C Comware",
    "mikrotik_routeros": "MikroTik RouterOS",
}
