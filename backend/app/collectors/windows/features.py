"""
windows.features — Этап 7: Windows Features, Capabilities и Drivers.

Драйверы сохраняются в inventory.drivers для справки,
но НЕ добавляются в software — имя драйвера это путь к .inf,
а не название продукта, и CVE-матчинг по ним не работает.
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem

logger = logging.getLogger(__name__)




class WindowsFeaturesCollector(Collector):
    name = "windows.features"

    _PS_FEATURES = r"""
$ErrorActionPreference='Stop'
try {
    if (-not (Get-Module -ListAvailable ServerManager)) { Write-Output '__UNSUPPORTED__'; return }
    Import-Module ServerManager -ErrorAction Stop | Out-Null
    $f = Get-WindowsFeature -ErrorAction Stop
    if ($f) { $f | Select-Object Name,DisplayName,FeatureType,Version,@{n="State";e={[string]$_.InstallState}},Installed | ConvertTo-Json -Compress -Depth 2 }
    else { Write-Output '[]' }
} catch { throw }
"""

    _PS_CAPS = r"""
$ErrorActionPreference='Stop'
try {
    if (-not (Get-Command Get-WindowsCapability -ErrorAction SilentlyContinue)) { Write-Output '__UNSUPPORTED__'; return }
    $caps = Get-WindowsCapability -Online -ErrorAction Stop
    if ($caps) { $caps | Select-Object Name,@{n="State";e={[string]$_.State}},DisplayName | ConvertTo-Json -Compress -Depth 2 }
    else { Write-Output '[]' }
} catch { throw }
"""

    _PS_DRIVERS = r"""
$ErrorActionPreference='Stop'
try {
    if (-not (Get-Command Get-WindowsDriver -ErrorAction SilentlyContinue)) { Write-Output '__UNSUPPORTED__'; return }
    $drv = Get-WindowsDriver -Online
    if ($drv) {
        $drv | Select-Object Driver,OriginalFileName,ClassName,
                             ProviderName,Date,Version |
               ConvertTo-Json -Compress -Depth 2
    } else { Write-Output '[]' }
} catch { throw }
"""

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        sources = {
            "windows_feature": await self._collect_features(connection, inventory),
            "windows_capability": await self._collect_capabilities(connection, inventory),
            "driver": await self._collect_drivers(connection, inventory),
        }
        for source, status in sources.items():
            inventory.coverage[source] = {"collector": self.name, "status": status}
        outcomes = set(sources.values())
        if outcomes <= {CollectionStatus.SUCCESS, CollectionStatus.EMPTY}:
            return CollectionStatus.SUCCESS if CollectionStatus.SUCCESS in outcomes else CollectionStatus.EMPTY
        if outcomes == {CollectionStatus.UNSUPPORTED}:
            return CollectionStatus.UNSUPPORTED
        return CollectionStatus.PARTIAL


    async def _collect_features(self, connection, inventory: RawInventory) -> CollectionStatus:
        try:
            raw = (await connection.run(self._PS_FEATURES)).strip()
        except Exception as exc:
            logger.debug("features: %s", exc)
            return CollectionStatus.UNAVAILABLE
        if raw == "__UNSUPPORTED__":
            return CollectionStatus.UNSUPPORTED
        if raw == "[]":
            return CollectionStatus.EMPTY
        if not raw:
            return CollectionStatus.FAILED
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return CollectionStatus.FAILED
        if isinstance(data, dict):
            data = [data]

        for x in data:
            name = (x.get("Name") or "").strip()
            if not name:
                continue
            display = (x.get("DisplayName") or name).strip()
            ftype = (x.get("FeatureType") or "").strip()
            inventory.features.append({
                "name": name, "display_name": display, "type": ftype,
                "state": x.get("State"), "version": x.get("Version"),
            })
            if not x.get("Installed"):
                continue
            version = str(x["Version"]) if x.get("Version") else "unknown"
            inventory.software.append(SoftwareItem(
                name=display or name,
                version=version,
                vendor="Microsoft",
                source="windows_feature",
                source_package=name,
                ecosystem="windows",
                architecture="unknown",
                evidence={"type": "windows_feature", "name": name, "feature_type": ftype},
            ))
        return CollectionStatus.SUCCESS

    # Windows Capabilities без CVE-ценности
    _CAP_NOISE_PREFIXES = (
        "Language.",
        "Hello.Face.",
        "DirectX.Configuration.",
        "App.StepsRecorder",
        "OneCoreUAP.OneSync",
        "Windows.Client.Shell",
        "MathRecognizer",
        "Print.Fax.Scan",
        "Print.Management",
    )

    async def _collect_capabilities(self, connection, inventory: RawInventory) -> CollectionStatus:
        try:
            raw = (await connection.run(self._PS_CAPS)).strip()
        except Exception as exc:
            logger.debug("capabilities: %s", exc)
            return CollectionStatus.UNAVAILABLE
        if raw == "__UNSUPPORTED__":
            return CollectionStatus.UNSUPPORTED
        if raw == "[]":
            return CollectionStatus.EMPTY
        if not raw:
            return CollectionStatus.FAILED
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return CollectionStatus.FAILED
        if isinstance(data, dict):
            data = [data]

        for x in data:
            name = (x.get("Name") or "").strip()
            if not name:
                continue

            # Фильтр: системные capabilities без CVE
            if any(name.startswith(p) for p in self._CAP_NOISE_PREFIXES):
                continue

            cap_name, _, cap_ver = name.partition("~~~~")
            cap_ver = cap_ver or "installed"
            display = (x.get("DisplayName") or cap_name).strip()
            inventory.capabilities.append({
                "name": name, "display_name": display, "version": None if cap_ver == "installed" else cap_ver,
                "state": x.get("State"),
            })
            if x.get("State") != "Installed":
                continue
            inventory.software.append(SoftwareItem(
                name=display or cap_name,
                version=cap_ver,
                version_upstream=cap_ver,
                vendor="Microsoft",
                source="windows_capability",
                source_package=cap_name,
                ecosystem="windows",
                architecture="unknown",
                evidence={"type": "windows_capability", "capability_name": name},
            ))
        return CollectionStatus.SUCCESS


    async def _collect_drivers(self, connection, inventory: RawInventory) -> CollectionStatus:
        """
        Драйверы сохраняются в inventory.drivers для справки,
        но НЕ добавляются в software.

        Причина: имя драйвера — это путь к .inf файлу
        (C:\\Windows\\System32\\DriverStore\\...\\cnlb0ra64.inf),
        а не читаемое название продукта. CVE-матчинг по .inf-путям
        не работает, а в software они создают только шум.
        """
        try:
            raw = (await connection.run(self._PS_DRIVERS)).strip()
        except Exception as exc:
            logger.debug("drivers: %s", exc)
            return CollectionStatus.UNAVAILABLE
        if raw == "__UNSUPPORTED__":
            return CollectionStatus.UNSUPPORTED
        if raw == "[]":
            return CollectionStatus.EMPTY
        if not raw:
            return CollectionStatus.FAILED
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return CollectionStatus.FAILED
        if isinstance(data, dict):
            data = [data]

        seen: set[str] = set()
        for x in data:
            orig_file = (x.get("OriginalFileName") or "").strip()
            driver_name = (x.get("Driver") or "").strip()
            key = (orig_file or driver_name).lower()
            if key in seen:
                continue
            seen.add(key)

            inventory.drivers.append({
                "name": driver_name,
                "file": orig_file,
                "provider": x.get("ProviderName") or None,
                "version": x.get("Version") or None,
                "class": x.get("ClassName") or None,
                "date": str(x.get("Date") or ""),
            })

        logger.debug("drivers: collected %d (not added to software)", len(inventory.drivers))
        return CollectionStatus.SUCCESS
