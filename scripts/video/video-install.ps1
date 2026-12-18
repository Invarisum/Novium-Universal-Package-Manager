# NUPM video installer — the custom installer used on camera.
#
# Bare-metal VM friendly: installs Python via winget if missing, then
# installs NUPM from the local repo (editable), registers shims on PATH,
# prints the clean beats the camera sees. Everything is idempotent so a
# botched take can re-run it.

param(
    [string]$Repo = 'C:\Users\uchih\Novium software stack\Novium Universal Package Manager',
    [string]$InstallRoot = 'C:\nupm-studio',
    [string]$Version = '1.4.0'
)

$ErrorActionPreference = 'Stop'
$binDir = Join-Path $InstallRoot 'bin'

Write-Host ''
Write-Host '  NUPM — video installer' -ForegroundColor Cyan
Write-Host "  repo:    $Repo"
Write-Host "  target:  $InstallRoot"
Write-Host ''

# 1. Python (winget installs it if the VM has none)
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host '  [1/4] installing Python via winget...' -ForegroundColor DarkGray
    winget install -e --id Python.Python.3.13 --accept-source-agreements --accept-package-agreements --silent
    $env:PATH = "$env:LOCALAPPDATA\Programs\Python\Python313\Scripts;$env:LOCALAPPDATA\Programs\Python\Python313;$env:PATH"
} else {
    Write-Host '  [1/4] python launcher found' -ForegroundColor DarkGray
}

# 2. Editable install from the repo (latest code, always)
Write-Host '  [2/4] installing NUPM (editable) from the repo...' -ForegroundColor DarkGray
& py -m pip install -e "$Repo" --disable-pip-version-check --no-input -q
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

# 3. Shim directory on PATH (C:\nupm-studio\bin)
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$shimNupm = Join-Path $binDir 'nupm.cmd'
@"
@echo off
py "$Repo\novium-upm.py" %*
exit /b %ERRORLEVEL%
"@ | Set-Content -LiteralPath $shimNupm -Encoding ASCII
Copy-Item -LiteralPath $shimNupm -Destination (Join-Path $binDir 'novium-upm.cmd') -Force
@"
@echo off
py "$Repo\novium.py" %*
exit /b %ERRORLEVEL%
"@ | Set-Content -LiteralPath (Join-Path $binDir 'novium.cmd') -Encoding ASCII

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (($userPath -split ';') -notcontains $binDir) {
    [Environment]::SetEnvironmentVariable('Path', "$binDir;$userPath", 'User')
}
if (($env:PATH -split ';') -notcontains $binDir) {
    $env:PATH = "$binDir;$env:PATH"
}

# 4. Verify on camera
Write-Host '  [3/4] verifying...' -ForegroundColor DarkGray
$versionLine = & (Join-Path $binDir 'nupm.cmd') --version 2>$null
Write-Host "  [4/4] $versionLine" -ForegroundColor Green
Write-Host ''
Write-Host "  NUPM $Version - ready. No terminal restart needed." -ForegroundColor Green
Write-Host ''
