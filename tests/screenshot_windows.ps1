# Starts the built exe in smoke-test mode and screenshots the desktop.
# Usage (from repo root):  pwsh tests/screenshot_windows.ps1 dist\SpotiBuild.exe
param([Parameter(Mandatory = $true)][string]$Exe)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

$out = Join-Path (Get-Location) "screenshots"
New-Item -ItemType Directory -Force -Path $out | Out-Null
$demo = Join-Path $env:RUNNER_TEMP "mds-demo"
python tests/make_demo_drive.py $demo
$py = (Get-Command python).Source
$fake = (Resolve-Path tests/fake_spotdl.py).Path

function Shoot([string]$name, [int]$wait, [hashtable]$vars) {
    foreach ($k in @("MDS_DEMO_DIALOG", "MDS_SHOW_SETUP", "MDS_SPLASH", "MDS_ANIMATE", "MUSICDRIVESYNC_SPOTDL", "MUSICDRIVESYNC_FFMPEG")) {
        Remove-Item "Env:$k" -ErrorAction SilentlyContinue
    }
    foreach ($k in $vars.Keys) { Set-Item "Env:$k" $vars[$k] }
    $p = Start-Process -FilePath $Exe -ArgumentList @("--path", "`"$demo`"", "--smoke-test", "11") -PassThru
    $null = $p.Handle  # so ExitCode is available later
    Start-Sleep -Seconds $wait
    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
    $bmp.Save((Join-Path $out "windows-$name.png"))
    $g.Dispose(); $bmp.Dispose()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "Window reported an error during '$name' (exit $($p.ExitCode))" }
    Write-Host "saved windows-$name.png"
}

$fakeTools = @{ MUSICDRIVESYNC_SPOTDL = (ConvertTo-Json -Compress @($py, $fake)); MUSICDRIVESYNC_FFMPEG = $py }
Shoot "splash" 3 ($fakeTools + @{ MDS_SPLASH = "1" })  # also checks the taskbar button after the intro
Shoot "main" 7 $fakeTools
Shoot "liquid" 7 ($fakeTools + @{ MDS_ANIMATE = "1"; MDS_DEMO_DIALOG = "prune" })  # pre-rendered dialog animation
Shoot "syncing" 6 ($fakeTools + @{ MDS_DEMO_DIALOG = "syncing" })
Shoot "add" 7 ($fakeTools + @{ MDS_DEMO_DIALOG = "add" })
Shoot "prune" 6 ($fakeTools + @{ MDS_DEMO_DIALOG = "prune" })
Shoot "settings" 6 ($fakeTools + @{ MDS_DEMO_DIALOG = "settings" })
Shoot "settings-pc" 6 ($fakeTools + @{ MDS_DEMO_DIALOG = "settings-pc" })
Shoot "menu" 6 ($fakeTools + @{ MDS_DEMO_DIALOG = "menu" })
Shoot "setup" 8 @{ MDS_SHOW_SETUP = "1"; MUSICDRIVESYNC_SPOTDL = "C:\nonexistent\spotdl.exe" }
