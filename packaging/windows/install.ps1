# SpotiBuild installer for Windows (no admin rights needed).
# Copies SpotiBuild.exe to %LOCALAPPDATA%\Programs\SpotiBuild, adds Start menu (and
# optionally desktop) shortcuts, and registers it in Settings > Apps so it can be
# uninstalled like any other app.   Run via "Install SpotiBuild.cmd".
param([switch]$NoDesktop, [switch]$Quiet)
$ErrorActionPreference = "Stop"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here "SpotiBuild.exe"
if (-not (Test-Path $src)) { Write-Host "SpotiBuild.exe wasn't found next to this script." -ForegroundColor Red; exit 1 }

$dest = Join-Path $env:LOCALAPPDATA "Programs\SpotiBuild"
$exe = Join-Path $dest "SpotiBuild.exe"
Write-Host "Installing SpotiBuild to $dest ..." -ForegroundColor Cyan

# Close a running copy so the file can be replaced
Get-Process -Name "SpotiBuild" -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Host "Closing the running SpotiBuild..."
    $_.CloseMainWindow() | Out-Null; Start-Sleep -Seconds 2
    if (-not $_.HasExited) { $_ | Stop-Process -Force }
}

New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item $src $exe -Force
Copy-Item (Join-Path $here "uninstall.ps1") (Join-Path $dest "uninstall.ps1") -Force
Copy-Item (Join-Path $here "Uninstall SpotiBuild.cmd") (Join-Path $dest "Uninstall SpotiBuild.cmd") -Force
$readme = Join-Path $here "README.txt"
if (Test-Path $readme) { Copy-Item $readme (Join-Path $dest "README.txt") -Force }
Unblock-File -Path $exe -ErrorAction SilentlyContinue   # drop the "downloaded from the internet" mark

$version = ""
try { $version = (& $exe --version 2>$null | Select-Object -First 1) -replace '^\D*', '' } catch {}

# Shortcuts
$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($path) {
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $exe
    $lnk.WorkingDirectory = $dest
    $lnk.IconLocation = "$exe,0"
    $lnk.Description = "Sync Spotify playlists to USB drives and MP3 players"
    $lnk.Save()
}
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
New-Shortcut (Join-Path $startMenu "SpotiBuild.lnk")
$wantDesktop = -not $NoDesktop
if (-not $NoDesktop -and -not $Quiet) {
    $answer = Read-Host "Add a desktop shortcut too? (Y/n)"
    $wantDesktop = -not ($answer -match '^(n|no)$')
}
if ($wantDesktop) { New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "SpotiBuild.lnk") }

# Settings > Apps entry (per user)
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotiBuild"
New-Item -Path $key -Force | Out-Null
$uninstall = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""
$size = [int]((Get-Item $exe).Length / 1KB)
$values = @{
    DisplayName = "SpotiBuild"; DisplayIcon = "$exe,0"; Publisher = "TheFarawayDev"
    DisplayVersion = $version; InstallLocation = $dest; UninstallString = $uninstall
    QuietUninstallString = "$uninstall -Quiet"; URLInfoAbout = "https://github.com/TheFarawayDev/spotibuild"
    HelpLink = "https://github.com/TheFarawayDev/spotibuild/releases"
}
foreach ($k in $values.Keys) { Set-ItemProperty -Path $key -Name $k -Value $values[$k] }
Set-ItemProperty -Path $key -Name "EstimatedSize" -Value $size -Type DWord
Set-ItemProperty -Path $key -Name "NoModify" -Value 1 -Type DWord
Set-ItemProperty -Path $key -Name "NoRepair" -Value 1 -Type DWord

Write-Host ""
Write-Host "Done! SpotiBuild $version is installed." -ForegroundColor Green
Write-Host "Open it from the Start menu. To remove it: Settings > Apps > SpotiBuild > Uninstall."
if (-not $Quiet) {
    $open = Read-Host "Open SpotiBuild now? (Y/n)"
    if (-not ($open -match '^(n|no)$')) { Start-Process $exe }
}
