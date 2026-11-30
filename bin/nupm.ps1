#!/usr/bin/env pwsh
# Fast PowerShell shim: native client first, then the lightest working Python.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$entry = Join-Path (Split-Path -Parent $scriptDir) "novium-upm.py"
$fast = Join-Path $scriptDir "nupm-fast.exe"
if (Test-Path -LiteralPath $fast) {
    & $fast @args
    if ($LASTEXITCODE -ne 3) { exit $LASTEXITCODE }
}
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
Write-Error "nupm: no working Python 3.10+ interpreter found (tried py, python, python3)"
exit 127
