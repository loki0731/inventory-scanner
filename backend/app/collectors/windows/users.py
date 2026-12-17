import json

from pydantic import ValidationError

from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, UserAccount


class WindowsUsersCollector(Collector):
    name = "windows.users"

    _COMMAND = r"""
$ErrorActionPreference = 'Stop'
$system = Get-CimInstance -ClassName Win32_ComputerSystem -Property DomainRole
$partial = $false
$localUsers = @()
$localSidPrefixes = @{}
if ($system.DomainRole -lt 4) {
    try {
        $localUsers = @(Get-CimInstance -ClassName Win32_UserAccount -Property Name,SID,Disabled `
            -Filter "LocalAccount = TRUE AND Domain = '$env:COMPUTERNAME'" | ForEach-Object {
                $localSidPrefixes[($_.SID -replace '-\d+$', '')] = $true
                @{ name = $_.Name; sid = $_.SID; enabled = -not $_.Disabled; account_type = 'local' }
            })
    } catch {
        $partial = $true
    }
}

$domainUsers = @()
try {
    $profiles = Get-CimInstance -ClassName Win32_UserProfile -Property SID,Special -Filter "Special = FALSE"
    $domainUsers = @(foreach ($profile in $profiles) {
        $sid = $profile.SID
        if ($sid -notmatch '^S-1-5-21(-\d+){4}$' -or
            $localSidPrefixes.ContainsKey(($sid -replace '-\d+$', ''))) {
            continue
        }
        try {
            $name = ([System.Security.Principal.SecurityIdentifier]::new($sid)).Translate([System.Security.Principal.NTAccount]).Value
            $localAuthority = $env:COMPUTERNAME + [char]92
            if ($system.DomainRole -lt 4 -and $name.StartsWith($localAuthority, [System.StringComparison]::OrdinalIgnoreCase)) {
                continue
            }
            @{ name = $name; sid = $sid; account_type = 'domain' }
        } catch {
            $partial = $true
        }
    })
} catch {
    $partial = $true
}
ConvertTo-Json -InputObject @{ partial = $partial; items = ($localUsers + $domainUsers) } -Compress
"""

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        data = json.loads(await connection.run(self._COMMAND))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError("Invalid Windows user inventory")

        partial = data.get("partial") is True
        users = {}
        for item in data["items"]:
            try:
                user = UserAccount.model_validate(item)
                if user.sid is None or (user.account_type == "local" and user.enabled is None):
                    partial = True
                    continue
                users.setdefault(user.identity(), user)
            except ValidationError:
                partial = True

        inventory.users.extend(users.values())
        if partial:
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if users else CollectionStatus.EMPTY
