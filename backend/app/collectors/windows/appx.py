"""
windows.appx — AppX / MSIX Store-приложения.
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem

logger = logging.getLogger(__name__)

_PUBLISHER_RE = re.compile(r'(?:CN|O|L|S|C)=([^,]+)')

# GUID-имена — системные заглушки без читаемого названия
_GUID_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
    re.IGNORECASE,
)

# Bloatware и системные компоненты без CVE-ценности
_NOISE_PREFIXES = (
    # Рантаймы и фреймворки
    "Microsoft.NET.Native.",
    "Microsoft.VCLibs.",
    "Microsoft.UI.Xaml.",
    "Microsoft.WindowsAppRuntime.",
    "Microsoft.Services.Store.",
    "Microsoft.Advertising.",
    # Xbox
    "Microsoft.Xbox.",
    "Microsoft.XboxApp",
    "Microsoft.XboxGame",
    "Microsoft.XboxSpeech",
    # Развлекательный bloatware
    "Microsoft.BingWeather",
    "Microsoft.Microsoft3DViewer",
    "Microsoft.MicrosoftSolitaireCollection",
    "Microsoft.MixedReality.Portal",
    "Microsoft.ZuneMusic",
    "Microsoft.ZuneVideo",
    "Microsoft.WindowsMaps",
    "Microsoft.WindowsAlarms",
    "Microsoft.WindowsCamera",
    "Microsoft.WindowsSoundRecorder",
    "Microsoft.WindowsFeedbackHub",
    "Microsoft.YourPhone",
    "Microsoft.Wallet",
    "Microsoft.GetHelp",
    "Microsoft.Getstarted",
    "Microsoft.People",
    "Microsoft.StorePurchaseApp",
    # Системные заглушки и inbox-брокеры
    "Microsoft.AAD.BrokerPlugin",
    "Microsoft.AccountsControl",
    "Microsoft.AsyncTextService",
    "Microsoft.BioEnrollment",
    "Microsoft.CredDialogHost",
    "Microsoft.ECApp",
    "Microsoft.LockApp",
    "Microsoft.Win32WebViewHost",
    "Microsoft.Windows.Apprep.",
    "Microsoft.Windows.AssignedAccess",
    "Microsoft.Windows.CallingShellApp",
    "Microsoft.Windows.CloudExperienceHost",
    "Microsoft.Windows.ContentDeliveryManager",
    "Microsoft.Windows.NarratorQuickStart",
    "Microsoft.Windows.OOBENetwork",
    "Microsoft.Windows.ParentalControls",
    "Microsoft.Windows.PeopleExperienceHost",
    "Microsoft.Windows.PinningConfirmationDialog",
    "Microsoft.Windows.PrintQueueActionCenter",
    "Microsoft.Windows.SecHealthUI",
    "Microsoft.Windows.SecureAssessmentBrowser",
    "Microsoft.Windows.ShellExperienceHost",
    "Microsoft.Windows.StartMenuExperienceHost",
    "Microsoft.Windows.XGpuEjectDialog",
    "Microsoft.WindowsStore",
    "Microsoft.LanguageExperiencePackru",
    "Microsoft.LanguageExperiencePackuk",
    "MicrosoftWindows.Client.CBS",
    "MicrosoftWindows.UndockedDevKit",
    "NcsiUwpApp",
    "Windows.CBSPreview",
    "Windows.ContactSupport",
    "Windows.PrintDialog",
    "windows.immersivecontrolpanel",
    # Медиа-кодеки (нет upstream CVE для appx-версий)
    "Microsoft.VP9VideoExtensions",
    "Microsoft.WebMediaExtensions",
    "Microsoft.WebpImageExtension",
    # Языковые пакеты
    "Microsoft.549981C3F5F10",   # Cortana
)


def _clean_publisher(raw: str | None) -> str | None:
    if not raw:
        return None
    m = _PUBLISHER_RE.search(raw)
    return m.group(1).strip() if m else raw.strip()




class WindowsAppxCollector(Collector):
    name = "windows.appx"

    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
$scope = 'all_users'
$pkgs = try {
    Get-AppxPackage -AllUsers -ErrorAction Stop
} catch {
    $scope = 'current_user'
    Get-AppxPackage -ErrorAction Stop
}
$packages = @($pkgs | Select-Object Name,@{n="Version";e={[string]$_.Version}},Publisher,PublisherId,Architecture,
    PackageFullName,PackageFamilyName,IsFramework,IsResourcePackage,InstallLocation)
[pscustomobject]@{scope=$scope;packages=$packages} | ConvertTo-Json -Compress -Depth 3
"""

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("appx collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw:
            return CollectionStatus.UNAVAILABLE

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.warning("appx: bad JSON", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        scope = data["scope"]
        data = data["packages"]

        added = skipped = 0

        for x in data:
            name = (x.get("Name") or "").strip()
            version = (x.get("Version") or "unknown").strip() or "unknown"
            if not name:
                continue

            # GUID-имена
            if _GUID_RE.match(name):
                skipped += 1
                continue

            # Bloatware и системные компоненты
            if any(name.startswith(p) for p in _NOISE_PREFIXES):
                skipped += 1
                continue

            publisher_raw = x.get("Publisher") or ""
            publisher = _clean_publisher(publisher_raw)

            arch_raw = x.get("Architecture")
            if isinstance(arch_raw, int):
                arch = {0: "x86", 9: "x64", 11: "neutral", 12: "arm64"}.get(arch_raw, "neutral")
            else:
                arch = {"x64": "x64", "x86": "x86", "arm64": "arm64"}.get(
                    str(arch_raw or "neutral").lower(), "neutral"
                )

            is_framework = bool(x.get("IsFramework"))

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                raw_name=x.get("Name"),
                raw_version=x.get("Version"),
                version_upstream=version,
                vendor=publisher,
                source="appx",
                source_package=x.get("PackageFamilyName") or name,
                ecosystem="windows",
                architecture=arch,
                evidence={
                    "raw_record": x,
                    "install_location": x.get("InstallLocation"),
                    "type": "appx",
                    "package_full_name": x.get("PackageFullName"),
                    "package_family_name": x.get("PackageFamilyName"),
                    "is_framework": is_framework,
                    "publisher_raw": publisher_raw,
                },
            ))
            added += 1

        logger.info("appx: +%d packages, skipped %d (noise)", added, skipped)

        if scope != "all_users":
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if added else CollectionStatus.EMPTY
