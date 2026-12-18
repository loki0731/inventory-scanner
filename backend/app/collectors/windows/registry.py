"""
windows.registry — реестровый коллектор (HKLM + HKCU + HKU).

Фильтры шума:
  - KB-обновления (идут в updates)
  - VC++ Additional/Minimum Runtime (оставляем только Redistributable)
  - Office MUI/Proofing/Shared компоненты (оставляем только основные продукты)
  - Security/Update patches для Office (идут в updates)
  - Дубли по нормализованному имени (Kaspersky EN + RU)
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import RawInventory, SoftwareItem

logger = logging.getLogger(__name__)




# Office MUI/Proofing/Shared — внутренние компоненты, не продукты
_OFFICE_COMPONENT_RE = re.compile(
    r'\bMUI\b|\bProofing\b|\bOSM\b|\b32-bit Components\b'
    r'|Korrekturhilfen|Засоби перевірки|Средства проверки правописания'
    r'|Shared MUI|Shared 32-bit',
    re.IGNORECASE,
)

# VC++ sub-packages — оставляем только Redistributable
_VCPP_SUBPACKAGE_RE = re.compile(
    r'Microsoft Visual C\+\+.*(Additional Runtime|Minimum Runtime)',
    re.IGNORECASE,
)

# Office Security/Update patches — идут в updates
_OFFICE_PATCH_RE = re.compile(
    r'^(Security Update|Update) for Microsoft (Office|OneNote|PowerPoint|'
    r'Outlook|Word|Excel|Publisher|Visio|Project|Skype for Business)',
    re.IGNORECASE,
)


class WindowsRegistryCollector(Collector):
    name = "windows.registry"

    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
$paths = @(
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKCU:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
try {
    Get-ChildItem 'registry::HKEY_USERS' -ErrorAction Stop |
        Where-Object { $_.Name -notmatch '_Classes$' } |
        ForEach-Object {
            $paths += "registry::$($_.Name)\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
            $paths += "registry::$($_.Name)\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*"
        }
} catch {}


Get-ItemProperty $paths -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -and $_.DisplayName -notmatch '^KB\d+' } |
    Select-Object DisplayName,DisplayVersion,Publisher,InstallDate,
                  InstallLocation,URLInfoAbout,PSChildName,PSPath,EstimatedSize,SystemComponent,ParentKeyName,ParentDisplayName |
    ConvertTo-Json -Compress -Depth 3
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("registry collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw:
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning("registry: bad JSON", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        if isinstance(data, dict):
            data = [data]

        added = skipped = 0

        for x in data:
            display_name = (x.get("DisplayName") or "").strip()
            if not display_name:
                continue

            # VC++ Additional/Minimum Runtime — дублируют Redistributable
            if _VCPP_SUBPACKAGE_RE.search(display_name):
                skipped += 1
                continue

            # Office MUI/Proofing компоненты
            if _OFFICE_COMPONENT_RE.search(display_name):
                skipped += 1
                continue

            # Office Security/Update patches
            if _OFFICE_PATCH_RE.search(display_name):
                skipped += 1
                continue

            version = (x.get("DisplayVersion") or "unknown").strip() or "unknown"
            publisher = (x.get("Publisher") or "").strip() or None
            pspath = x.get("PSPath") or ""
            arch = "x86" if "wow6432node" in pspath.casefold() else "unknown"
            product_code = (x.get("PSChildName") or "").strip() or None

            inventory.software.append(SoftwareItem(
                name=display_name,
                version=version,
                raw_name=x.get("DisplayName"),
                raw_version=x.get("DisplayVersion"),
                version_upstream=version,
                vendor=publisher,
                source="registry",
                source_package=display_name,
                ecosystem="windows",
                architecture=arch,
                evidence={
                    "raw_record": x,
                    "type": "registry",
                    "source": "uninstall",
                    "path": pspath,
                    "product_code": product_code,
                    "install_location": x.get("InstallLocation") or None,
                    "url": x.get("URLInfoAbout") or None,
                    "install_date": x.get("InstallDate") or None,
                },
            ))
            added += 1

        logger.info("registry: +%d entries, skipped %d (noise/duplicates)", added, skipped)
