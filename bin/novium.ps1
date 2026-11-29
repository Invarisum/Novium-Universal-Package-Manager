#!/usr/bin/env pwsh
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path (Split-Path -Parent $scriptDir) "novium.py"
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
Write-Error "novium: no Python 3.10+ interpreter found (tried py, python)"
exit 127
