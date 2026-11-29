#!/usr/bin/env pwsh
# Fast PowerShell shim: native client first, then the lightest Python path.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path (Split-Path -Parent $scriptDir) "novium-upm.py"
$fast = Join-Path $scriptDir "nupm-fast.exe"
if (Test-Path -LiteralPath $fast) {
    & $fast @args
    if ($LASTEXITCODE -ne 3) { exit $LASTEXITCODE }
}
# Prefer the py launcher over a bare `python` (which may be missing or old).
$pyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($pyLauncher) {
    & $pyLauncher.Source -3 -S $entry @args
    exit $LASTEXITCODE
}
$py = Get-Command python -ErrorAction SilentlyContinue
if ($py) {
    & $py.Source -S $entry @args
    exit $LASTEXITCODE
}
Write-Error "nupm: no Python 3.10+ interpreter found (tried py, python)"
exit 127
