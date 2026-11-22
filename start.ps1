param([switch]$Install, [switch]$Dev)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3 -m venv .venv
    } else {
        python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11 or newer and try again.' }
    $Install = $true
}
if ($Install) {
    $requirements = if ($Dev) { 'requirements-dev.txt' } else { 'requirements.txt' }
    & $pythonPath -m pip install -r $requirements
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
Write-Host 'Market Pulse: http://127.0.0.1:8080 (Ctrl+C to stop)'
& $pythonPath -m app.main

