# Removes SpotiBuild installed by install.ps1. Your drives and their music are never touched.
param([switch]$Quiet, [switch]$RemoveSettings)
$ErrorActionPreference = "Continue"

$dest = Join-Path $env:LOCALAPPDATA "Programs\SpotiBuild"
Write-Host "Uninstalling SpotiBuild..." -ForegroundColor Cyan

Get-Process -Name "SpotiBuild" -ErrorAction SilentlyContinue | ForEach-Object {
    $_.CloseMainWindow() | Out-Null; Start-Sleep -Seconds 2
    if (-not $_.HasExited) { $_ | Stop-Process -Force }
}

$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\SpotiBuild.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "SpotiBuild.lnk"
Remove-Item $startMenu, $desktop -Force -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotiBuild" -Recurse -Force -ErrorAction SilentlyContinue

# Settings (API keys, cookies path, cover cache) live in %APPDATA%\SpotiBuild
$settings = Join-Path $env:APPDATA "SpotiBuild"
if ((Test-Path $settings) -and -not $RemoveSettings -and -not $Quiet) {
    $answer = Read-Host "Also delete your SpotiBuild settings (Spotify keys, cover cache)? (y/N)"
    $RemoveSettings = $answer -match '^(y|yes)$'
}
if ($RemoveSettings) { Remove-Item $settings -Recurse -Force -ErrorAction SilentlyContinue }

# The folder holds this script, so delete it a moment after we exit.
if (Test-Path $dest) {
    Start-Process -WindowStyle Hidden -FilePath "cmd.exe" -ArgumentList "/c timeout /t 2 /nobreak >nul & rmdir /s /q `"$dest`""
}
Write-Host "SpotiBuild was removed. Your drives and their music are untouched." -ForegroundColor Green
if (-not $Quiet) { Read-Host "Press Enter to close" | Out-Null }
