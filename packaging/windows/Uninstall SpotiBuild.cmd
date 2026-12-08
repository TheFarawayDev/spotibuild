@echo off
rem Removes SpotiBuild. Your drives and their music are not touched.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" %*
