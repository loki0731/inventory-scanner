# Query volume and physical disk metadata without traversing their files.
STORAGE_PS = r'''
$ErrorActionPreference = 'SilentlyContinue'
function Get-StorageBus($Value) {
    $buses = @{
        '1'='SCSI'; '2'='ATAPI'; '3'='ATA'; '4'='IEEE 1394'; '5'='SSA'; '6'='Fibre Channel'
        '7'='USB'; '8'='RAID'; '9'='iSCSI'; '10'='SAS'; '11'='SATA'; '12'='SD'; '13'='MMC'
        '14'='Virtual'; '15'='File Backed Virtual'; '16'='Storage Spaces'; '17'='NVMe'; '18'='SCM'; '19'='UFS'
    }
    $key = [string]$Value
    if ($buses.ContainsKey($key)) { return $buses[$key] }
    return $key
}
$logicalDisks = @(Get-CimInstance Win32_LogicalDisk -ErrorAction SilentlyContinue)
$physicalDisks = @(Get-Disk -ErrorAction SilentlyContinue)
$partitions = @(Get-Partition -ErrorAction SilentlyContinue)
$storageDevices = @(
    foreach ($volume in $logicalDisks) {
        $letter = $volume.DeviceID
        $partition = $partitions | Where-Object { "$($_.DriveLetter):" -eq $letter } | Select-Object -First 1
        $disk = if ($partition) {
            $physicalDisks | Where-Object { $_.Number -eq $partition.DiskNumber } | Select-Object -First 1
        }
        $legacy = if (-not $disk -and $volume.DriveType -in @(2,3)) {
            Get-CimAssociatedInstance -InputObject $volume -Association Win32_LogicalDiskToPartition -ErrorAction SilentlyContinue |
                ForEach-Object {
                    Get-CimAssociatedInstance -InputObject $_ -Association Win32_DiskDriveToDiskPartition -ErrorAction SilentlyContinue
                } | Select-Object -First 1
        }
        $bus = if ($disk) { Get-StorageBus $disk.BusType } elseif ($legacy) { [string]$legacy.InterfaceType } else { '' }
        $usb = $bus -eq 'USB' -or ($legacy -and $legacy.PNPDeviceID -match '^USB(STOR)?\\')
        $removable = $usb -or $volume.DriveType -eq 2 -or $bus -in @('SD','MMC','IEEE 1394','1394')
        $kind = if ($usb) { 'USB' } elseif ($removable) { 'Removable' }
            elseif ($volume.DriveType -eq 4) { 'Network' } elseif ($volume.DriveType -eq 5) { 'Optical' }
            elseif ($volume.DriveType -eq 3) { 'Fixed' } else { 'Unknown' }
        # A drive reporting DriveType=3 can still be an external SSD or flash drive.
        # If the physical transport cannot be verified, skip it.
        $internal = if ($disk) {
            $bus -in @('ATA','SATA','SAS','SCSI','NVMe','RAID','Virtual','File Backed Virtual','Storage Spaces','SCM','UFS')
        } else { $bus -in @('IDE','ATA','SATA','NVMe') }
        [pscustomobject]@{
            name=$letter; label=$volume.VolumeName; type=$kind; bus=$bus; size_bytes=$volume.Size
            removable=[bool]$removable; software_scan=[bool]($volume.DriveType -eq 3 -and $internal -and -not $removable)
        }
    }
    foreach ($disk in $physicalDisks) {
        $bus = Get-StorageBus $disk.BusType
        if ($bus -in @('USB','SD','MMC','IEEE 1394','1394') -and
            -not ($partitions | Where-Object { $_.DiskNumber -eq $disk.Number -and $_.DriveLetter -match '[A-Z]' })) {
            [pscustomobject]@{
                name="Disk $($disk.Number)"; label=$disk.FriendlyName; type=if ($bus -eq 'USB') {'USB'} else {'Removable'}
                bus=$bus; size_bytes=$disk.Size; removable=$true; software_scan=$false
            }
        }
    }
)
'''

# Use only verified internal drive letters. Reject reparse points (including
# mounted volumes, junctions and symlinks) before opening their contents.
LOCAL_PATH_PS = r'''
$localDrives = @($storageDevices | Where-Object { $_.software_scan } | ForEach-Object { $_.name })
function Test-LocalStoragePath {
    param([string]$Path)
    if (-not $Path -or $Path -notmatch '^[A-Za-z]:[\\/]') { return $false }
    $drive = $Path.Substring(0,2)
    if ($drive -notin $localDrives) { return $false }
    try { $full = [System.IO.Path]::GetFullPath($Path) } catch { return $false }
    $current = $drive + '\'
    foreach ($part in ($full.Substring(3) -split '[\\/]' | Where-Object { $_ })) {
        $current = Join-Path $current $part
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if (-not $item -or ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { return $false }
    }
    return $true
}
'''
