# Start OBD Live on Windows: the Bluetooth bridge (if not running) and the dashboard server.
# The Windows counterpart of start.sh. Run it through start.bat.
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { Write-Host 'The Python environment is missing. Run setup.bat first.'; exit 1 }

function Get-ObdProcess([string]$script) {
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -like "*$script*" })
}
function Stop-ObdProcess([string]$script) {
    $found = Get-ObdProcess $script
    foreach ($p in $found) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    return ($found.Count -gt 0)
}

# --replay / --demo need no car, and --port talks to a serial port directly: no bridge for those
$needBridge = -not ($args | Where-Object { $_ -in '--replay', '--demo', '--port' })
if ($needBridge -and (Get-ObdProcess 'bt_bridge_win.py').Count -eq 0) {
    Write-Host 'Starting the Bluetooth bridge (link to the ELM327). Its log is logs\bridge.log'
    # pythonw = no console window; the bridge keeps running until stop.bat
    Start-Process -FilePath (Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe') -ArgumentList 'bt_bridge_win.py' -WorkingDirectory $PSScriptRoot
}
if (Stop-ObdProcess 'obd_dashboard.py') { Start-Sleep -Seconds 1 }

Write-Host 'Dashboard: http://127.0.0.1:8327   (Ctrl+C stops it)'
# In live mode the dashboard keeps the PC and screen awake by itself while it runs; the lid must stay open.
& $py -u obd_dashboard.py --open @args
exit $LASTEXITCODE
