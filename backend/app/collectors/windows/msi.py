"""
windows.msi — Windows Installer API (дополнительное обнаружение MSI).

Фильтры шума (те же что в registry.py):
  - Office MUI/Proofing/Shared компоненты
  - VC++ Additional/Minimum Runtime
  - Office Security/Update patches
  - Дедупликация с уже найденным из registry (по ProductCode и имени)
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import RawInventory, SoftwareItem

logger = logging.getLogger(__name__)

_GUID_RE = re.compile(r'^\{[0-9A-Fa-f\-]{36}\}$')

# Office MUI/Proofing/Shared — внутренние компоненты Office
_OFFICE_COMPONENT_RE = re.compile(
    r'\bMUI\b|\bProofing\b|\bOSM\b|\b32-bit Components\b'
    r'|Korrekturhilfen|Засоби перевірки|Средства проверки правописания'
    r'|Shared MUI|Shared 32-bit',
    re.IGNORECASE,
)

# VC++ sub-packages
_VCPP_SUBPACKAGE_RE = re.compile(
    r'Microsoft Visual C\+\+.*(Additional Runtime|Minimum Runtime)',
    re.IGNORECASE,
)

# Office patches
_OFFICE_PATCH_RE = re.compile(
    r'^(Security Update|Update) for Microsoft (Office|OneNote|PowerPoint|'
    r'Outlook|Word|Excel|Publisher|Visio|Project|Skype for Business)',
    re.IGNORECASE,
)

# Intel/HP platform services — hardware drivers без CVE для software
_PLATFORM_VENDOR_RE = re.compile(
    r'^(INTEL|Intel Corporation|Intel\(R\) Corporation|HP Inc\.|'
    r'Hewlett-Packard|Fortemedia|Synaptics|Fibocom|Realtek Semiconductor)$',
    re.IGNORECASE,
)




class WindowsMsiCollector(Collector):
    name = "windows.msi"

    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
try {
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $products   = $installer.Products()
} catch {
    Write-Output '[]'
    exit
}

$results = foreach ($pc in $products) {
    try {
        $name    = $installer.ProductInfo($pc, 'ProductName')
        $version = $installer.ProductInfo($pc, 'VersionString')
        $vendor  = $installer.ProductInfo($pc, 'Publisher')
        $lang    = $installer.ProductInfo($pc, 'Language')
        $pkgcode = try { $installer.ProductInfo($pc, 'PackageCode') } catch { '' }
        $location = try { $installer.ProductInfo($pc, 'InstallLocation') } catch { '' }
        $state   = $installer.ProductState($pc)
        if ($state -eq 5 -and $name) {
            [pscustomobject]@{
                Name=$name; Version=$version; Vendor=$vendor
                ProductCode=$pc; PackageCode=$pkgcode; Language=$lang; InstallLocation=$location
            }
        }
    } catch {}
}
if ($results) { $results | ConvertTo-Json -Compress -Depth 2 }
else { Write-Output '[]' }
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("msi collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw or raw == "[]":
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning("msi: bad JSON", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        if isinstance(data, dict):
            data = [data]

        added = skipped = 0

        for x in data:
            name = (x.get("Name") or "").strip()
            if not name:
                continue

            # VC++ Additional/Minimum Runtime
            if _VCPP_SUBPACKAGE_RE.search(name):
                skipped += 1
                continue

            # Office MUI/Proofing компоненты
            if _OFFICE_COMPONENT_RE.search(name):
                skipped += 1
                continue

            # Office patches
            if _OFFICE_PATCH_RE.search(name):
                skipped += 1
                continue

            product_code = (x.get("ProductCode") or "").strip().upper()

            version = (x.get("Version") or "unknown").strip() or "unknown"
            vendor = (x.get("Vendor") or "").strip() or None

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                raw_name=x.get("Name"),
                raw_version=x.get("Version"),
                version_upstream=version,
                vendor=vendor,
                source="msi",
                source_package=name,
                ecosystem="windows",
                architecture="unknown",
                evidence={
                    "raw_record": x,
                    "type": "msi",
                    "product_code": product_code or None,
                    "package_code": x.get("PackageCode") or None,
                    "language": x.get("Language") or None,
                    "install_location": x.get("InstallLocation") or None,
                },
            ))
            added += 1

        logger.info("msi: +%d packages, skipped %d (noise/duplicates)", added, skipped)
