'''Detect per-user desktop applications backed by Start Menu shortcuts.'''
import json
import ntpath
import re

from app.collectors.base import Collector
from app.collectors.windows.storage import LOCAL_PATH_PS, STORAGE_PS
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem

# Neither the shortcut nor the application is executed. Only shortcut target
# and executable version metadata are used as evidence.
_IGNORED_EXE = re.compile(
    r"^(?:unins\d*|uninstall|update|updater|helper|crashreport|squirrel)\.exe$"
    r"|(?:setup|installer|uninstaller)(?:[_. -].*)?\.exe$", re.I,
)


class WindowsUserAppsCollector(Collector):
    name = "windows.user_app"

    _PS = STORAGE_PS + LOCAL_PATH_PS + r'''
function Get-MenuLinks {
    param([string]$Directory, [int]$Depth = 5)
    Get-ChildItem -LiteralPath $Directory -Filter '*.lnk' -File -ErrorAction SilentlyContinue |
        Where-Object { -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) }
    if ($Depth -gt 0) {
        Get-ChildItem -LiteralPath $Directory -Directory -ErrorAction SilentlyContinue |
            Where-Object { -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) } |
            ForEach-Object { Get-MenuLinks $_.FullName ($Depth - 1) }
    }
}

$shell = New-Object -ComObject WScript.Shell
if (-not $shell) { throw 'Cannot read Start Menu shortcuts' }
$profiles = @(Get-CimInstance Win32_UserProfile | Where-Object { -not $_.Special -and $_.LocalPath })
$results = [System.Collections.Generic.List[object]]::new()

foreach ($profile in $profiles) {
    $appData = Join-Path $profile.LocalPath 'AppData'
    $menu = Join-Path $appData 'Roaming\Microsoft\Windows\Start Menu\Programs'
    if (-not (Test-LocalStoragePath $menu)) { continue }
    foreach ($link in (Get-MenuLinks $menu)) {
        try {
            $shortcut = $shell.CreateShortcut($link.FullName)
            $target = [System.IO.Path]::GetFullPath($shortcut.TargetPath)
        } catch { continue }
        $appDataPrefix = $appData.TrimEnd('\') + '\'
        if (-not $target.StartsWith($appDataPrefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
        if ($target -match '\\(?:Temp|Cache|Caches|Downloads|Packages|INetCache|Temporary Internet Files)\\') { continue }
        if (-not (Test-LocalStoragePath $target)) { continue }

        # Squirrel applications may point at their local Update.exe launcher.
        # Resolve only the executable explicitly named by the shortcut.
        if ([System.IO.Path]::GetFileName($target) -eq 'Update.exe') {
            if ($shortcut.Arguments -notmatch '(?:^|\s)--processStart(?:=|\s+)["'']?([\w .-]+\.exe)(?:["'']|\s|$)') { continue }
            $exe = $Matches[1]
            $parent = Split-Path $target -Parent
            $target = $null
            $versions = Get-ChildItem -LiteralPath $parent -Directory -Filter 'app-*' |
                Where-Object { -not ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -and $_.Name -match '^app-\d' } |
                Sort-Object LastWriteTime -Descending
            foreach ($version in $versions) {
                $candidate = Join-Path $version.FullName $exe
                if (Test-LocalStoragePath $candidate) { $target = $candidate; break }
            }
            if (-not $target) { continue }
        }
        $file = Get-Item -LiteralPath $target -ErrorAction SilentlyContinue
        if (-not $file -or $file.PSIsContainer -or $file.Extension -ne '.exe' -or
            $file.Name -match '^(?:unins\d*|uninstall|update|updater|helper|crashreport|squirrel)\.exe$|(?:setup|installer|uninstaller)(?:[_. -].*)?\.exe$') { continue }
        $vi = $file.VersionInfo
        if (-not $vi.ProductName -or (-not $vi.ProductVersion -and -not $vi.FileVersion)) { continue }
        $results.Add([pscustomobject]@{
            ProductName=$vi.ProductName; Version=if ($vi.ProductVersion) {$vi.ProductVersion} else {$vi.FileVersion}
            Publisher=$vi.CompanyName; Path=$file.FullName; Shortcut=$link.FullName
            Profile=$profile.LocalPath; UserSid=$profile.SID
        })
    }
}
ConvertTo-Json -InputObject @($results.ToArray()) -Compress -Depth 3
'''

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        raw = await connection.run(self._PS)
        if not raw.strip():
            return CollectionStatus.UNAVAILABLE
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise ValueError("Invalid user application inventory")
        for entry in entries:
            name = (entry.get("ProductName") or "").strip()
            version = (entry.get("Version") or "").strip()
            path = entry.get("Path") or ""
            if not name or not version or not path or _IGNORED_EXE.search(ntpath.basename(path)):
                continue
            profile = entry.get("Profile") or ""
            shortcut = entry.get("Shortcut") or ""
            if not ntpath.isabs(profile):
                continue
            appdata = ntpath.normcase(ntpath.join(profile, "AppData")) + "\\"
            menu = ntpath.join(appdata, r"roaming\microsoft\windows\start menu\programs") + "\\"
            if not ntpath.normcase(ntpath.normpath(path)).startswith(appdata):
                continue
            if not ntpath.normcase(ntpath.normpath(shortcut)).startswith(menu):
                continue
            inventory.software.append(SoftwareItem(
                name=name, version=version, version_upstream=version,
                raw_name=name, raw_version=version, vendor=(entry.get("Publisher") or "").strip() or None,
                source="user_app", source_package=name, ecosystem="windows", architecture="unknown",
                evidence={"type": "start_menu_shortcut", "path": path, "shortcut": entry.get("Shortcut"),
                          "user_sid": entry.get("UserSid")},
            ))
        # Only accessible profiles and applications with shortcuts are covered.
        return CollectionStatus.PARTIAL
