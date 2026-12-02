@echo off
rem Windows launcher for setup.ps1 (works even when PowerShell scripts are disabled on this PC)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
