# Stop the dashboard and the Bluetooth bridge. The Windows counterpart of stop.sh. Run it through stop.bat.
function Stop-ObdProcess([string]$script) {
    $found = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -like "*$script*" })
    foreach ($p in $found) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    return ($found.Count -gt 0)
}
if (Stop-ObdProcess 'obd_dashboard.py') { Write-Host 'dashboard stopped' }
if (Stop-ObdProcess 'bt_bridge_win.py') {
    # the bridge had no chance to say goodbye: remove its status so the dashboard does not read it as alive
    Remove-Item (Join-Path $PSScriptRoot 'logs\bridge_status.json') -ErrorAction SilentlyContinue
    Write-Host 'bridge stopped'
}
