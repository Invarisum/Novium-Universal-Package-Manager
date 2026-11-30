#!/usr/bin/env pwsh
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path (Split-Path -Parent $scriptDir) "novium.py"
$pyLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($pyLauncher) {
    & $pyLauncher.Source -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) {
        & $pyLauncher.Source -3 -S $entry @args
        exit $LASTEXITCODE
    }
}
foreach ($name in @('python', 'python3')) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) {
        & $cmd.Source -S $entry @args
        exit $LASTEXITCODE
    }
}
Write-Error "novium: no working Python 3.10+ interpreter found (tried py, python, python3)"
exit 127
