#!/usr/bin/env pwsh
# nupm-launcher.ps1 — single entrypoint for NUPM on PowerShell.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir = Join-Path $scriptDir '..'
$entry = Join-Path (Resolve-Path $rootDir) 'novium-upm.py'
$fast = Join-Path $scriptDir 'nupm-fast.exe'
if (Test-Path -LiteralPath $fast) {
    & $fast @args
    if ($LASTEXITCODE -ne 3) { exit $LASTEXITCODE }
}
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
