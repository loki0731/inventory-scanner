"""
windows.pkgmgr — Этап 4: пакетные менеджеры (WinGet, Chocolatey, Scoop).

Каждый источник опрашивается независимо с собственным fallback.
Результаты помечаются разными source-значениями для корректного
дедупликации и CVE-матчинга.

PURL:
  winget     → pkg:generic/<publisher>/<name>@<version>?source=winget
  chocolatey → pkg:chocolatey/<name>@<version>
  scoop      → pkg:scoop/<bucket>/<name>@<version>
"""
import json
import logging
import re

from app.collectors.base import Collector
from app.domain.inventory import RawInventory, SoftwareItem

logger = logging.getLogger(__name__)




# ---------------------------------------------------------------------------
# WinGet
# ---------------------------------------------------------------------------

class WinGetCollector(Collector):
    name = "windows.winget"

    # winget list --source winget вызывается через PowerShell.
    # --accept-source-agreements нужен чтобы не висел на confirm.
    # Вывод winget — не JSON, поэтому парсим текстовую таблицу.
    # Используем winget export → JSON (более надёжно).
    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
$wg = Get-Command winget -ErrorAction SilentlyContinue
if (-not $wg) { Write-Output '[]'; exit }

$tmp = [System.IO.Path]::GetTempFileName() + '.json'
try {
    & winget export -o $tmp --accept-source-agreements --disable-interactivity 2>$null | Out-Null
    if (Test-Path $tmp) {
        $data = Get-Content $tmp -Raw | ConvertFrom-Json
        $data.Sources | ForEach-Object {
            $src = $_.SourceDetails.Name
            $_.Packages | ForEach-Object {
                [pscustomobject]@{
                    Name=$_.PackageIdentifier; Version=''; Publisher=''; Source=$src
                }
            }
        } | ConvertTo-Json -Compress -Depth 2
    } else { Write-Output '[]' }
} finally {
    Remove-Item $tmp -ErrorAction SilentlyContinue
}
"""

    # winget export не содержит версии — берём через winget list
    _PS_LIST = r"""
$ErrorActionPreference='SilentlyContinue'
$wg = Get-Command winget -ErrorAction SilentlyContinue
if (-not $wg) { Write-Output '[]'; exit }

$lines = & winget list --accept-source-agreements --disable-interactivity 2>$null
# Пропускаем header-строки и разделитель
$results = $lines | Where-Object { $_ -match '\S' } | Select-Object -Skip 2 |
    ForEach-Object {
        # Колонки разделены 2+ пробелами
        $cols = ($_ -split '\s{2,}').Trim() | Where-Object { $_ }
        if ($cols.Count -ge 3) {
            [pscustomobject]@{ Name=$cols[0]; Id=$cols[1]; Version=$cols[2]; Source=if($cols[3]){$cols[3]}else{''} }
        }
    } | Where-Object { $_ }
if ($results) { $results | ConvertTo-Json -Compress -Depth 2 }
else { Write-Output '[]' }
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS_LIST)
        except Exception as exc:
            logger.warning("winget collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw or raw == "[]":
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise

        if isinstance(data, dict):
            data = [data]

        for x in data:
            name = (x.get("Name") or x.get("Id") or "").strip()
            if not name:
                continue
            pkg_id = (x.get("Id") or "").strip() or None
            version = (x.get("Version") or "unknown").strip() or "unknown"
            source = (x.get("Source") or "winget").strip()

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                version_upstream=version,
                vendor=None,
                source="winget",
                source_package=pkg_id,
                raw_name=x.get("Name"),
                raw_version=x.get("Version"),
                ecosystem="windows",
                architecture="unknown",
                evidence={"type": "winget", "package_id": pkg_id, "source": source},
            ))


# ---------------------------------------------------------------------------
# Chocolatey
# ---------------------------------------------------------------------------

class ChocolateyCollector(Collector):
    name = "windows.chocolatey"

    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
$choco = Get-Command choco -ErrorAction SilentlyContinue
if (-not $choco) { Write-Output '[]'; exit }

$lines = & choco list --local-only --limit-output 2>$null
$results = $lines | Where-Object { $_ -match '\|' } | ForEach-Object {
    $p = $_ -split '\|'
    if ($p.Count -ge 2) {
        [pscustomobject]@{ Name=$p[0].Trim(); Version=$p[1].Trim() }
    }
} | Where-Object { $_ }
if ($results) { $results | ConvertTo-Json -Compress -Depth 2 }
else { Write-Output '[]' }
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("chocolatey collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw or raw == "[]":
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise

        if isinstance(data, dict):
            data = [data]

        for x in data:
            name = (x.get("Name") or "").strip()
            version = (x.get("Version") or "unknown").strip() or "unknown"
            if not name:
                continue

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                version_upstream=version,
                vendor=None,
                source="chocolatey",
                source_package=name,
                ecosystem="windows",
                architecture="unknown",
                evidence={"type": "chocolatey"},
            ))


# ---------------------------------------------------------------------------
# Scoop
# ---------------------------------------------------------------------------

class ScoopCollector(Collector):
    name = "windows.scoop"

    # Scoop установлен per-user, поэтому запускаем из профиля текущего пользователя
    _PS = r"""
$ErrorActionPreference='SilentlyContinue'
$scoop = Get-Command scoop -ErrorAction SilentlyContinue
if (-not $scoop) {
    # Пробуем найти напрямую
    $scoopPath = "$env:USERPROFILE\scoop\shims\scoop.ps1"
    if (-not (Test-Path $scoopPath)) { Write-Output '[]'; exit }
}

$lines = & scoop list 2>$null
$results = $lines | Where-Object { $_ -match '^\s+\S' } | ForEach-Object {
    $cols = ($_ -split '\s+') | Where-Object { $_ }
    if ($cols.Count -ge 2) {
        $bucket = if ($cols[2]) { $cols[2].Trim('[]') } else { 'main' }
        [pscustomobject]@{ Name=$cols[0]; Version=$cols[1]; Bucket=$bucket }
    }
} | Where-Object { $_ }
if ($results) { $results | ConvertTo-Json -Compress -Depth 2 }
else { Write-Output '[]' }
"""

    async def collect(self, connection, inventory: RawInventory) -> None:
        try:
            raw = await connection.run(self._PS)
        except Exception as exc:
            logger.warning("scoop collector failed", exc_info=True, extra={"event_code": "COLLECTOR_FAILED"})
            raise

        raw = raw.strip()
        if not raw or raw == "[]":
            return

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise

        if isinstance(data, dict):
            data = [data]

        for x in data:
            name = (x.get("Name") or "").strip()
            version = (x.get("Version") or "unknown").strip() or "unknown"
            bucket = (x.get("Bucket") or "main").strip()
            if not name:
                continue

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                version_upstream=version,
                vendor=None,
                source="scoop",
                source_package=name,
                ecosystem="windows",
                architecture="unknown",
                evidence={"type": "scoop", "bucket": bucket},
            ))
