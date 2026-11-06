#!/usr/bin/env pwsh
# nupm-launcher.ps1 — single entrypoint for NUPM on PowerShell.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir = Join-Path $scriptDir '..'
$entry = Join-Path (Resolve-Path $rootDir) 'novium-upm.py'

foreach ($py in @('python3', 'python', 'py')) {
    if (Get-Command $py -ErrorAction SilentlyContinue) {
        & $py $entry $args
        exit $LASTEXITCODE
    }
}

Write-Error "nupm: no Python interpreter found (tried python3, python, py)"
exit 127
