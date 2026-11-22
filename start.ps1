param([switch]$Install, [switch]$Dev)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
function Test-PulsePython([string]$Executable, [string[]]$Prefix = @()) {
    if (-not (Get-Command $Executable -ErrorAction SilentlyContinue)) { return $false }
    try {
        & $Executable @Prefix -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' *> $null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}
if (-not (Test-PulsePython $pythonPath)) {
    $bootstrap = $null
    $bootstrapArgs = @()
    if (Test-PulsePython 'py' @('-3.12')) {
        $bootstrap = 'py'; $bootstrapArgs = @('-3.12')
    } elseif (Test-PulsePython 'py' @('-3')) {
        $bootstrap = 'py'; $bootstrapArgs = @('-3')
    } elseif (Test-PulsePython 'python') {
        $bootstrap = 'python'
    } else {
        $codexPython = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
        if (Test-PulsePython $codexPython) { $bootstrap = $codexPython }
    }
    if (-not $bootstrap) { throw 'Python 3.11+ was not found. Install Python, then run start.cmd again.' }
    Write-Host 'Creating or repairing the project Python environment...'
    & $bootstrap @bootstrapArgs -m venv .venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-PulsePython $pythonPath)) {
        throw 'Could not repair .venv. Check file permissions and Python installation.'
    }
    $Install = $true
}
# An interrupted installation can leave a working interpreter without dependencies.
try {
    & $pythonPath -c 'import nicegui, numpy, httpx, pydantic_settings, websockets, tzdata' *> $null
    if ($LASTEXITCODE -ne 0) { $Install = $true }
} catch { $Install = $true }
if ($Install) {
    $requirements = if ($Dev) { 'requirements-dev.txt' } else { 'requirements.txt' }
    $ErrorActionPreference = 'Continue'
    & $pythonPath -m pip install -r $requirements
    $installExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($installExit -ne 0) { throw 'Dependency installation failed.' }
}
Write-Host 'Market Pulse: http://127.0.0.1:8080 (Ctrl+C to stop)'
$ErrorActionPreference = 'Continue'
& $pythonPath -m app.main
$appExit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($appExit -ne 0) { throw "Market Pulse exited with code $appExit. See the error above." }

