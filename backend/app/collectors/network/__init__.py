from .cisco_ios import CiscoIOSCollector
from .detect import NetworkDetectCollector
from .generic import GenericNetworkCollector
from .huawei_vrp import HuaweiVRPCollector
from .juniper_junos import JuniperJunosCollector
from .mikrotik_routeros import MikrotikRouterOSCollector

# vendor_id (см. collectors.network.detect._PROBES) -> класс коллектора аппаратной части.
# Новый вендор добавляется без изменений в scan_service: достаточно
# добавить сигнатуру распознавания в detect.py и запись в этот словарь.
VENDOR_COLLECTORS: dict[str, type] = {
    "cisco_ios": CiscoIOSCollector,
    "cisco_nxos": CiscoIOSCollector,
    "arista_eos": CiscoIOSCollector,
    "huawei_vrp": HuaweiVRPCollector,
    "h3c_comware": HuaweiVRPCollector,
    "juniper_junos": JuniperJunosCollector,
    "mikrotik_routeros": MikrotikRouterOSCollector,
}


def pick_network_collector(vendor: str | None):
    return VENDOR_COLLECTORS.get(vendor, GenericNetworkCollector)()


__all__ = [
    "NetworkDetectCollector", "VENDOR_COLLECTORS", "pick_network_collector",
    "CiscoIOSCollector", "HuaweiVRPCollector", "JuniperJunosCollector",
    "MikrotikRouterOSCollector", "GenericNetworkCollector",
]
