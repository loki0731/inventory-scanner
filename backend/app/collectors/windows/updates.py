import json
import logging

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory

logger = logging.getLogger(__name__)


class WindowsUpdateCollector(Collector):
    """
    Собирает установленные KB-обновления Windows.

    Два источника с fallback:
      1. Get-HotFix (быстро, но иногда требует прав)
      2. Win32_QuickFixEngineering (более широкое покрытие)

    Обновления намеренно НЕ включаются в software-список —
    они хранятся отдельно в inventory.updates и имеют собственную
    логику матчинга с MSRC (Microsoft Security Response Center).
    """

    name = "windows.updates"

    _COMMANDS = [
        (
            "Get-HotFix -ErrorAction Stop | Select-Object HotFixID,Description,InstalledOn,InstalledBy"
            " | ConvertTo-Json -Compress",
            "Get-HotFix",
        ),
        (
            "Get-CimInstance Win32_QuickFixEngineering -ErrorAction Stop"
            " | Select-Object HotFixID,Description,InstalledOn"
            " | ConvertTo-Json -Compress",
            "Win32_QuickFixEngineering",
        ),
    ]

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        for ps, source in self._COMMANDS:
            try:
                raw = await connection.run(ps)
                if not raw.strip():
                    inventory.updates = []
                    return CollectionStatus.EMPTY

                data = json.loads(raw)
                if isinstance(data, dict):
                    data = [data]

                inventory.updates = [
                    {
                        "kb": x.get("HotFixID"),
                        "description": x.get("Description") or None,
                        "installed": True,
                        "installed_on": (
                            str(x["InstalledOn"]) if x.get("InstalledOn") else None
                        ),
                        "installed_by": x.get("InstalledBy") or None,
                        "evidence": {
                            "type": "powershell",
                            "source": source,
                        },
                    }
                    for x in data
                    if x.get("HotFixID")
                ]
                return CollectionStatus.SUCCESS if inventory.updates else CollectionStatus.PARTIAL

            except Exception as exc:
                logger.warning("Windows update collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})

        # Обновления — опциональные данные.
        # Не проваливаем скан если нет прав на их чтение.
        inventory.updates = []
        return CollectionStatus.UNAVAILABLE
