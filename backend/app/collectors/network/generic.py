"""
Fallback для оборудования, вендор которого не был распознан NetworkDetectCollector.

Ничего, кроме сырого баннера "show version", мы про такое устройство не
знаем, поэтому строим минимальный DeviceObservation с device_type="other" и
кладём текст баннера одной строкой в hardware — это по-прежнему полезнее,
чем совсем не создавать профиль устройства.
"""
from app.domain.inventory import CollectionStatus, RawInventory
from app.normalization.device import DeviceObservation

from .base import NetworkCollector, row


class GenericNetworkCollector(NetworkCollector):
    name = "network.hardware"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        s = inventory.system
        banner = (s.os_evidence or {}).get("version_text") or ""
        if not banner:
            try:
                banner = await connection.run("show version")
            except Exception:
                banner = ""
        first_line = next((line.strip() for line in banner.splitlines() if line.strip()), None)
        hw_row = row(raw_banner=first_line) if first_line else None

        inventory.device = DeviceObservation(
            device_type="other", vendor="Unknown", model=s.os_name or "unknown",
            platform=s.os_name or "Unknown network OS",
            hardware=[hw_row] if hw_row else [],
        )
        return CollectionStatus.PARTIAL
