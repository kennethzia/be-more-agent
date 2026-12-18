# Fixes "mmcblk0p1 not found" when the Jetson SD-card image was written straight onto an NVMe SSD.
# The image's boot file says the system is on the SD card (root=/dev/mmcblk0p1); this changes it to
# the SSD (root=/dev/nvme0n1p1). Uses WSL to edit the SSD's Linux partition from Windows.
#
# 1. Put the SSD back in its USB enclosure and plug it into this PC.
# 2. Open PowerShell **as Administrator** in this folder and run:
#      powershell -ExecutionPolicy Bypass -File jetson\fix_nvme_boot.ps1
$ErrorActionPreference = "Stop"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Please run this in PowerShell opened with 'Run as administrator' (WSL needs it to attach a disk)." }

# The SSD: a USB disk that isn't the Windows drive
$disks = @(Get-Disk | Where-Object { $_.BusType -eq "USB" -and -not $_.IsBoot -and -not $_.IsSystem -and $_.Size -gt 30GB })
if ($disks.Count -eq 0) { throw "No USB SSD found. Is the SSD plugged in through its USB enclosure?" }
if ($disks.Count -gt 1) {
    $disks | Format-Table Number, FriendlyName, @{n='SizeGB';e={[math]::Round($_.Size/1GB,1)}} -AutoSize
    throw "More than one USB disk is plugged in - unplug the others and run this again."
}
$d = $disks[0]
Write-Host ("SSD: disk {0}, {1}, {2} GB" -f $d.Number, $d.FriendlyName, [math]::Round($d.Size / 1GB, 1))
$ok = Read-Host "Fix the Jetson boot file on this disk? (y/n)"
if ($ok -notmatch '^y') { Write-Host "Cancelled."; exit 1 }

$dev = "\\.\PHYSICALDRIVE$($d.Number)"
$mnt = "/mnt/wsl/PHYSICALDRIVE$($d.Number)p1"
Write-Host "Attaching partition 1 (the Jetson's system partition) to WSL..."
wsl.exe --mount $dev --partition 1
if ($LASTEXITCODE -ne 0) { throw "wsl --mount failed (is WSL 2 installed and up to date? try: wsl --update)" }

try {
    $script = @"
set -e
f=$mnt/boot/extlinux/extlinux.conf
[ -f "`$f" ] || { echo "Can't find `$f - is this the Jetson SSD?"; exit 2; }
echo "--- before:"; grep -n 'root=' "`$f" || true
[ -f "`$f.sd-card.bak" ] || cp "`$f" "`$f.sd-card.bak"
sed -i 's#root=/dev/mmcblk0p1#root=/dev/nvme0n1p1#g' "`$f"
echo "--- after:"; grep -n 'root=' "`$f" || true
grep -q 'root=/dev/nvme0n1p1' "`$f" && echo "FIXED" || echo "WARNING: no root= line changed - send this output to Claude"
sync
"@
    # run it from a file (passing quotes on the command line is unreliable in Windows PowerShell)
    $sh = Join-Path $env:TEMP "fix_jetson_boot.sh"
    [IO.File]::WriteAllText($sh, ($script -replace "`r", ""), (New-Object Text.UTF8Encoding $false))
    $shWsl = "/mnt/" + $sh.Substring(0, 1).ToLower() + ($sh.Substring(2) -replace '\\', '/')
    wsl.exe -u root -e sh $shWsl
    Remove-Item $sh -ErrorAction SilentlyContinue
}
finally {
    Write-Host "Detaching the SSD from WSL..."
    wsl.exe --unmount $dev | Out-Null
}
Write-Host "Done. If it says FIXED: eject the SSD, put it back in the Jetson and power on."
Write-Host "(If Windows asks to format the disk, click Cancel.)"
