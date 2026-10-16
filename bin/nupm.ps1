#!/usr/bin/env pwsh
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyScript = Join-Path (Split-Path -Parent $scriptDir) "novium-upm.py"
& python $pyScript $args
exit $LASTEXITCODE
