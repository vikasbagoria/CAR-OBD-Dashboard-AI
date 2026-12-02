# One-time setup on Windows: the Python environment (.venv). The Windows counterpart of setup.sh.
# Run it through setup.bat, which works even when PowerShell scripts are disabled on this PC.
Set-Location $PSScriptRoot

function Test-Python([string]$exe, [string[]]$args) {
    # Microsoft Store placeholders and old Python releases must not be used.
    if (-not $exe) { return $false }
    try {
        $out = & $exe @args --version 2>&1
        return ($LASTEXITCODE -eq 0 -and "$out" -match 'Python 3\.(\d+)\.' -and [int]$Matches[1] -ge 11)
    } catch {
        return $false
    }
}

function Find-Python {
    foreach ($candidate in @(
        @{ Exe = 'py'; Args = @('-3') },
        @{ Exe = 'python'; Args = @() },
        @{ Exe = 'python3'; Args = @() }
    )) {
        $command = Get-Command $candidate.Exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command -and (Test-Python $command.Source $candidate.Args)) {
            return [pscustomobject]@{ Exe = $command.Source; Args = [string[]]$candidate.Args }
        }
    }

    # The installer may have added Python after this terminal was opened.
    $dirs = @(
        Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*", "$env:ProgramFiles\Python3*", 'C:\Python3*' `
            -Directory -ErrorAction SilentlyContinue
    ) | Sort-Object FullName -Descending

    foreach ($dir in $dirs) {
        $exe = Join-Path $dir.FullName 'python.exe'
        if ((Test-Path $exe) -and (Test-Python $exe @())) {
            return [pscustomobject]@{ Exe = $exe; Args = @() }
        }
    }
    return $null
}

$py = Find-Python
if ($null -eq $py) {
    Write-Host 'Python 3.11 or newer was not found. Install it, then run setup again:'
    Write-Host '   winget install Python.Python.3.13'
    exit 1
}

$launch = $py.Exe
if ($py.Args.Count -gt 0) { $launch += ' ' + ($py.Args -join ' ') }
Write-Host "1/2  Python environment (.venv) using $launch"
& $py.Exe @($py.Args) -m venv .venv
$venv = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venv)) { Write-Host 'Could not create .venv'; exit 1 }
& $venv -m pip install -q --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host 'Installing the Python packages failed (see the messages above).'; exit 1 }
New-Item -ItemType Directory -Force logs | Out-Null

Write-Host '2/2  Done.'
Write-Host ''
Write-Host 'Pair your ELM327 in Settings > Bluetooth & devices > Add device (it usually shows up as OBDII, PIN 1234), then:'
Write-Host '   .\start.bat            live dashboard'
Write-Host '   .\start.bat --replay   try it without a car, replaying a recorded drive'
