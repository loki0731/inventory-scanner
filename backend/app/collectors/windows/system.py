import json
from app.collectors.base import Collector
from app.collectors.windows.storage import STORAGE_PS
from app.domain.inventory import RawInventory


class WindowsSystemCollector(Collector):
    """
    Собирает системную информацию Windows-хоста через WinRM/PowerShell.

    Улучшения по сравнению с оригиналом:
      - добавлен SerialNumber (BIOS) — полезен для asset-tracking
      - добавлен реальный IP основного адаптера (не loopback, не APIPA)
      - Uptime вычисляется из LastBootUpTime
      - CPU-модель (не только кол-во ядер)
    """

    name = "windows.system"

    _PS = STORAGE_PS + (
        "$ErrorActionPreference='SilentlyContinue';"
        "$o=Get-CimInstance Win32_OperatingSystem;"
        "$c=Get-CimInstance Win32_ComputerSystem;"
        "$b=Get-CimInstance Win32_BIOS;"
        "$r=Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion';"
        "$fqdn=try{[System.Net.Dns]::GetHostEntry($env:COMPUTERNAME).HostName}"
        "  catch{$env:COMPUTERNAME};"
        "if ($fqdn -notlike '*.*' -and $c.PartOfDomain -and $c.Domain -like '*.*') {"
        "  $fqdn = $env:COMPUTERNAME + '.' + $c.Domain};"
        "$cpu=(Get-CimInstance Win32_Processor | Select-Object -First 1);"
        "$ip=(Get-NetIPAddress -AddressFamily IPv4"
        "  | Where-Object{$_.IPAddress -notmatch '^(127|169\\.254)' -and $_.PrefixOrigin -ne 'WellKnown'}"
        "  | Sort-Object InterfaceIndex | Select-Object -First 1 -ExpandProperty IPAddress);"
        "$addresses=Get-NetIPAddress | Where-Object{$_.IPAddress -notin @('127.0.0.1','::1')};"
        "$interfaces=@(Get-NetAdapter | Sort-Object ifIndex | ForEach-Object {"
        "  $adapter=$_;"
        "  [pscustomobject]@{name=$adapter.Name;mac=$adapter.MacAddress;"
        "    addresses=@($addresses | Where-Object{$_.InterfaceIndex -eq $adapter.ifIndex} |"
        "      ForEach-Object { '{0}/{1}' -f $_.IPAddress,$_.PrefixLength })}"
        "});"
        "$uptime=[int](((Get-Date) - $o.LastBootUpTime).TotalSeconds);"
        "[pscustomobject]@{"
        "  Hostname=$env:COMPUTERNAME;"
        "  FQDN=$fqdn;"
        "  Domain=$c.Domain;"
        "  OS=$o.Caption;"
        "  Version=$o.Version;"
        "  Build=$o.BuildNumber;"
        "  ProductName=$r.ProductName;EditionID=$r.EditionID;DisplayVersion=$r.DisplayVersion;"
        "  CurrentBuild=$r.CurrentBuild;UBR=$r.UBR;"
        "  Architecture=$o.OSArchitecture;"
        "  RAM=[int64]$c.TotalPhysicalMemory;"
        "  CPUName=$cpu.Name;"
        "  CPUCores=$c.NumberOfLogicalProcessors;"
        "  Serial=$b.SerialNumber;"
        "  IPAddress=$ip;"
        "  UptimeSeconds=$uptime;Interfaces=$interfaces;StorageDevices=$storageDevices"
        "} | ConvertTo-Json -Compress -Depth 5"
    )

    async def collect(self, connection, inventory: RawInventory) -> None:
        raw = await connection.run(self._PS)
        d = json.loads(raw)

        s = inventory.system
        s.platform = "windows"
        s.os_vendor = "Microsoft"
        s.os_name = d.get("OS")
        s.os_version = d.get("Version")
        s.os_evidence = {key: d.get(key) for key in (
            "ProductName", "EditionID", "DisplayVersion", "CurrentBuild", "UBR",
        )}
        s.os_evidence["full_version"] = (
            f"{s.os_version}.{d['UBR']}" if s.os_version and s.os_version.count(".") == 2 and d.get("UBR") is not None else s.os_version
        )
        s.build = str(d["Build"]) if d.get("Build") is not None else None
        s.architecture = d.get("Architecture")
        s.hostname = d.get("Hostname")
        s.fqdn = d.get("FQDN") or d.get("Hostname")
        s.domain = d.get("Domain")
        s.ram_bytes = d.get("RAM")
        s.ip_address = d.get("IPAddress")
        s.serial_number = d.get("Serial")
        s.network_interfaces = d.get("Interfaces") or []
        s.storage_devices = d.get("StorageDevices")
        s.uptime_seconds = d.get("UptimeSeconds")

        cpu_name = d.get("CPUName") or ""
        cpu_cores = d.get("CPUCores")
        s.cpu = f"{cpu_name} ({cpu_cores} logical cores)".strip() if cpu_name else (
            str(cpu_cores) if cpu_cores else None
        )
