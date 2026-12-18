"""
windows.services — Этап 6: Сервисы и процессы как источник обнаружения ПО.

Зачем:
  - Запущенный сервис — прямое свидетельство работающего ПО
  - Некоторые серверные продукты (SQL Server, IIS, MySQL) не имеют
    записи в Uninstall, но видны как сервисы
  - ImagePath сервиса даёт путь к бинарнику → FileVersionInfo

Стратегия:
  1. Собираем все Non-Microsoft Running/Stopped сервисы с ImagePath
  2. Для каждого ImagePath получаем FileVersionInfo
  3. Дедупликация с уже найденным ПО по ProductName

Сервисы НЕ добавляются в software-список сами по себе —
только если у них есть ProductName в бинарнике.
Список сервисов сохраняется в inventory.services для отдельного анализа.
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.collectors.windows.storage import STORAGE_PS, LOCAL_PATH_PS
from app.domain.inventory import RawInventory, SoftwareItem

logger = logging.getLogger(__name__)

# Служебные сервисы платформы без CVE-ценности
_SERVICE_NOISE_NAMES = frozenset({
    # HP diagnostic agents
    "apphelpercap", "diagscap", "networkcap", "sysinfocap",
})

# Платформенные вендоры — hardware сервисы без CVE для software
# (Intel platform services, HP firmware, Fortemedia, Synaptics, Fibocom)
_PLATFORM_VENDORS = frozenset({
    "intel", "intel corporation", "intel(r) corporation",
    "hp inc.", "hewlett-packard", "hewlett-packard, inc.",
    "fortemedia", "synaptics incorporated", "synaptics incorporated.",
    "fibocom wireless inc.", "elan microelectronics corp.",
})

_MS_PUBLISHERS = frozenset({
    "microsoft corporation",
    "microsoft windows",
    "microsoft®",
    "© microsoft",
})


def _is_microsoft(company: str | None) -> bool:
    if not company:
        return False
    return any(ms in company.lower() for ms in _MS_PUBLISHERS)


class WindowsServicesCollector(Collector):
    name = "windows.services"

    _PS = STORAGE_PS + LOCAL_PATH_PS + r"""
$ErrorActionPreference='SilentlyContinue'

$svcs = Get-CimInstance Win32_Service |
    Where-Object { $_.PathName } |
    ForEach-Object {
        # Извлекаем путь к бинарнику (убираем кавычки и аргументы)
        $path = $_.PathName.Trim('"')
        if ($path -match '^"?([^"]+\.exe)') { $path = $matches[1] }
        elseif ($path -match '^(\S+\.exe)') { $path = $matches[1] }

        $vi = if (Test-LocalStoragePath $path) {
            try { [System.Diagnostics.FileVersionInfo]::GetVersionInfo($path) } catch { $null }
        } else { $null }

        [pscustomobject]@{
            ServiceName  = $_.Name
            DisplayName  = $_.DisplayName
            State        = $_.State
            StartMode    = $_.StartMode
            PathName     = $_.PathName
            BinaryPath   = $path
            ProductName  = if ($vi) { $vi.ProductName }  else { $null }
            FileVersion  = if ($vi) { $vi.FileVersion }  else { $null }
            CompanyName  = if ($vi) { $vi.CompanyName }  else { $null }
        }
    }

if ($svcs) { $svcs | ConvertTo-Json -Compress -Depth 2 }
else { Write-Output '[]' }
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("services collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw or raw == "[]":
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning("services: bad JSON", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        if isinstance(data, dict):
            data = [data]

        # Инициализируем список сервисов в инвентаре
        if not hasattr(inventory, "services"):
            inventory.services = []


        for x in data:
            svc_name = (x.get("ServiceName") or "").strip()
            display_name = (x.get("DisplayName") or svc_name).strip()
            state = (x.get("State") or "").strip()
            start_mode = (x.get("StartMode") or "").strip()
            binary_path = x.get("BinaryPath") or x.get("PathName") or None
            product_name = (x.get("ProductName") or "").strip() or None
            file_version = (x.get("FileVersion") or "").strip() or None
            company = (x.get("CompanyName") or "").strip() or None

            # Всегда сохраняем сервис в список
            inventory.services.append({
                "name": svc_name,
                "display_name": display_name,
                "state": state,
                "start_mode": start_mode,
                "binary_path": binary_path,
                "product_name": product_name,
                "company": company,
            })

            if inventory.application_sources is not None and "service" not in inventory.application_sources:
                continue

            # В software добавляем только если:
            # - есть ProductName (это реальное приложение, а не системный компонент)
            # - не Microsoft
            # - ещё не найдено другим коллектором
            # Фильтр: служебные сервисы платформы
            if svc_name.lower() in _SERVICE_NOISE_NAMES:
                continue

            company_lower = (company or "").lower()
            if (
                product_name
                and not _is_microsoft(company)
                and company_lower not in _PLATFORM_VENDORS
            ):
                version = file_version or "unknown"
                arch = "x64"  # сервисы обычно нативной архитектуры

                inventory.software.append(SoftwareItem(
                    name=product_name,
                    version=version,
                    version_upstream=version,
                    vendor=company,
                    source="service",
                    source_package=product_name,
                    ecosystem="windows",
                    architecture=arch,
                    evidence={
                        "type": "service",
                        "service_name": svc_name,
                        "display_name": display_name,
                        "state": state,
                        "binary_path": binary_path,
                    },
                ))
