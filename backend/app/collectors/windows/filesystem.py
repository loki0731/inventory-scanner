"""
windows.filesystem — Portable и незарегистрированное ПО.

Фильтры шума (точечные, не выкидывают exe):
  - Имена-заглушки: "TODO: <Product name>", "<placeholder>"
  - Внутренние служебные модули: "Starter Module", "Updater Module"
  - Uninstaller-exe по имени файла: unins000.exe, squirrel.exe
  - Бессмысленные однословные внутренние компоненты: hash, trac, perl, extdst
  - Дубли по директории и нормализованному имени (1C/1С)
"""
import base64
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem

logger = logging.getLogger(__name__)


# Имена-заглушки — ProductName заполнен шаблоном, а не реальным именем
_PLACEHOLDER_RE = re.compile(
    r'^\s*TODO\b|<[^>]+>|\bplaceholder\b|\bunknown product\b',
    re.IGNORECASE,
)

# Служебные компоненты — только если ЭТО ВСЁ имя.
# "Starter Module" — мусор. "Kaspersky Module" — оставляем (есть бренд).
_HELPER_NAME_RE = re.compile(
    r'^(starter|updater?|update)\s+module$'
    r'|^(crash reporter|bug reporter|uninstall helper)$',
    re.IGNORECASE,
)

# Служебные бинарники по имени файла exe (не по ProductName)
_HELPER_FILE_RE = re.compile(
    r'^(unins\d*|uninst(all)?|squirrel|__redirect|elevate'
    r'|crashreport(er)?|bugreport(er)?)$',
    re.IGNORECASE,
)

# Однословные внутренние компоненты без бренда — не самостоятельные продукты
_MEANINGLESS_NAMES = frozenset({
    "hash", "trac", "perl", "agent", "launcher", "watcher",
    "extdst", "strongswancont", "basw", "baswguilauncher",
})

_NOISE_COMPANIES = frozenset({
    "microsoft corporation",
    "microsoft windows",
    "© microsoft corporation",
})

_NOISE_PRODUCTS = frozenset({
    "windows", "system32", "syswow64", "windowsapps",
    "microsoft", "common files", "internet explorer",
    "windows defender", "windows security",
})




class WindowsFilesystemCollector(Collector):
    name = "windows.filesystem"

    _PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$configured = @((ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__CONFIGURED_PATHS__')))))
$scope = [System.Collections.Generic.List[object]]::new()

$stdDirs = @(
    $env:ProgramFiles,
    ${env:ProgramFiles(x86)},
    $env:ProgramData,
    "$env:LOCALAPPDATA\Programs"
)
$appDataDirs = @($env:LOCALAPPDATA, $env:APPDATA)

if (Test-Path "$env:USERPROFILE\scoop\apps") {
    $stdDirs += "$env:USERPROFILE\scoop\apps"
}

$customDirs = @()
Get-PSDrive -PSProvider FileSystem |
    Where-Object { $_.Root -and (Test-Path $_.Root) } |
    ForEach-Object {
        $excludes = @('Windows','Program Files','Program Files (x86)','Users',
                      'ProgramData','System Volume Information','$Recycle.Bin',
                      'Recovery','Boot')
        Get-ChildItem -Path $_.Root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notin $excludes } |
            Where-Object {
                Get-ChildItem -Path $_.FullName -Filter '*.exe' -Recurse -Depth 2 `
                    -ErrorAction SilentlyContinue | Select-Object -First 1
            } |
            ForEach-Object { $customDirs += $_.FullName }
    }

$skipExeNames = @('uninstall','uninst','update','updater','updater64',
                   'crash','helper','setup','install','squirrel','elevate',
                   '__redirect','bugreport','watchdog','cpmsi_tool',
                   'os2_util','dmidecode','hash_check')

function Get-MainExe {
    param([string]$Dir)
    Get-ChildItem -Path $Dir -Filter '*.exe' -File -ErrorAction SilentlyContinue |
        Where-Object { $_.BaseName.ToLower() -notin $skipExeNames } |
        Sort-Object Length -Descending |
        Select-Object -First 1
}

$seenDirs = [System.Collections.Generic.HashSet[string]]::new(
    [System.StringComparer]::OrdinalIgnoreCase)
$result = [System.Collections.Generic.List[object]]::new()

function Process-Dir {
    param([string]$Dir, [int]$Depth, [bool]$Exact = $false)
    $readErrors = @()
    $root = Get-Item -LiteralPath $Dir -ErrorAction SilentlyContinue -ErrorVariable readErrors
    if (-not $root) {
        $scope.Add([pscustomobject]@{path=$Dir;status='UNAVAILABLE';entries=0;errors=$readErrors.Count})
        return
    }
    $files = if ($root.PSIsContainer) {
        Get-ChildItem -LiteralPath $Dir -Recurse -Depth $Depth -Filter '*.exe' -File -ErrorAction SilentlyContinue -ErrorVariable +readErrors
    } elseif ($Exact -and $root.Extension -eq '.exe') { $root }
    $status = if ($readErrors.Count) { 'PARTIAL' } else { 'SUCCESS' }
    $scope.Add([pscustomobject]@{path=$Dir;status=$status;entries=@($files).Count;errors=$readErrors.Count;depth=$Depth})
    $files |
    ForEach-Object {
        $exePath = $_.FullName
        $exeDir  = $_.DirectoryName
        $key = if ($Exact) { $exePath } else { $exeDir }
        if (-not $seenDirs.Add($key)) { return }

        $vi      = $_.VersionInfo
        $product = if ($vi.ProductName) { $vi.ProductName.Trim() } else { $null }
        $version = if ($vi.ProductVersion) { $vi.ProductVersion.Trim() } else { '' }
        $company = if ($vi.CompanyName)  { $vi.CompanyName.Trim()  } else { $null }
        $fver    = if ($vi.FileVersion)  { $vi.FileVersion.Trim()  } else { '' }

        if (-not $product -and $Exact) { $product = $_.BaseName }
        if (-not $product) {
            $mainExe = Get-MainExe -Dir $exeDir
            if (-not $mainExe -or $mainExe.FullName -ne $exePath) { return }
            $product = Split-Path $exeDir -Leaf
            if ($product -in @('bin','x64','x86','release','debug','app','dist','out')) {
                $product = Split-Path (Split-Path $exeDir -Parent) -Leaf
            }
        }

        if (-not $version) { $version = if ($fver) { $fver } else { 'unknown' } }

        $result.Add([pscustomobject]@{
            ProductName    = $product
            ProductVersion = $version
            CompanyName    = $company
            Path           = $exePath
            Directory      = $exeDir
            FileName       = $_.BaseName
        })
    }
}

foreach ($dir in $configured) { if ($dir) { Process-Dir $dir 2 $true } }
foreach ($dir in $stdDirs)     { if ($dir -and (Test-Path $dir)) { Process-Dir $dir 3 } }
foreach ($dir in $appDataDirs) { if ($dir -and (Test-Path $dir)) { Process-Dir $dir 2 } }
foreach ($dir in $customDirs)  { if (Test-Path $dir) { Process-Dir $dir 2 } }

[pscustomobject]@{software=@($result.ToArray());paths=@($scope.ToArray())} | ConvertTo-Json -Compress -Depth 4
"""

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus | None:
        encoded = base64.b64encode(json.dumps(inventory.portable_paths).encode()).decode()
        try:
            raw = await connection.run(self._PS.replace("__CONFIGURED_PATHS__", encoded))
        except Exception as exc:
            logger.warning("filesystem collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw:
            return None

        data = json.loads(raw)
        coverage = None
        if isinstance(data, dict) and "software" in data:
            paths = data.get("paths") or []
            data = data["software"] or []
            # The reported roots and traversal are bounded. Other user profiles
            # and deeper paths may contain software outside that scope.
            coverage = CollectionStatus.PARTIAL
            inventory.coverage["filesystem"] = {
                "collector": self.name, "status": coverage, "paths": paths,
                "scope": "Configured paths and readable standard application folders",
                "reason": "Bounded traversal of application folders",
            }
        if isinstance(data, dict):
            data = [data]

        added = skipped = 0

        for x in data:
            product = (x.get("ProductName") or "").strip()
            if not product:
                continue

            # Имена-заглушки: "TODO: <Product name>", "<placeholder>"
            if _PLACEHOLDER_RE.search(product):
                skipped += 1
                continue

            # Служебные модули: "Starter Module", "Updater Module"
            if _HELPER_NAME_RE.search(product):
                skipped += 1
                continue

            # Бессмысленные однословные внутренние компоненты
            if product.casefold() in _MEANINGLESS_NAMES:
                skipped += 1
                continue

            # Uninstaller-exe и подобное по имени файла
            filename = (x.get("FileName") or "").strip()
            if filename and _HELPER_FILE_RE.match(filename):
                skipped += 1
                continue

            # Папки-ресурсы внутри продуктов (не exe-продукты)
            if product.lower().endswith(("templates", "resources", "locale")):
                skipped += 1
                continue

            # Microsoft системный шум
            if product.casefold() in _NOISE_PRODUCTS:
                skipped += 1
                continue

            company = (x.get("CompanyName") or "").strip() or None
            if company and company.lower() in _NOISE_COMPANIES:
                skipped += 1
                continue

            directory = (x.get("Directory") or "").strip()
            path = (x.get("Path") or "").strip()

            version = (x.get("ProductVersion") or "unknown").strip() or "unknown"
            path_lower = path.lower()
            if "program files (x86)" in path_lower:
                arch = "x86"
            elif "\\arm64\\" in path_lower or "\\aarch64\\" in path_lower:
                arch = "arm64"
            else:
                arch = "x64"

            inventory.software.append(SoftwareItem(
                name=product,
                version=version,
                raw_name=x.get("ProductName"),
                raw_version=x.get("ProductVersion"),
                version_upstream=version,
                vendor=company,
                source="filesystem",
                source_package=product,
                ecosystem="windows",
                architecture=arch,
                evidence={
                    "raw_record": x,
                    "type": "filesystem",
                    "path": path or None,
                    "directory": directory or None,
                },
            ))
            added += 1

        logger.info(
            "filesystem: +%d apps, skipped %d (noise/duplicates)",
            added, skipped,
        )
        return coverage
