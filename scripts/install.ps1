#!/usr/bin/env pwsh
# install.ps1 — Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
$ErrorActionPreference = "Stop"

$repoUrl = $env:NOVIUM_REPO_URL -ne $null ? $env:NOVIUM_REPO_URL : "https://github.com/novium/nupm.git"
$installDir = $env:NOVIUM_INSTALL_DIR -ne $null ? $env:NOVIUM_INSTALL_DIR : "$HOME\.novium\nupm"
$binDir = $env:NOVIUM_BIN_DIR -ne $null ? $env:NOVIUM_BIN_DIR : "$HOME\AppData\Local\novium\bin"

New-Item -ItemType Directory -Force -Path $binDir | Out-Null

if (Test-Path $installDir) {
    Write-Host "nupm: already installed at $installDir. Pulling updates..."
    & git -C $installDir pull --ff-only || { Write-Host "nupm: pull failed, keeping existing copy." }
} else {
    Write-Host "nupm: cloning $repoUrl -> $installDir"
    & git clone --depth 1 $repoUrl $installDir
}

# Create a PATH shim that execs novium-upm.py from the install dir.
$shim = Join-Path $binDir "nupm.ps1"
@"
#!/usr/bin/env pwsh
& python "$installDir\novium-upm.py" $args
exit $LASTEXITCODE
"@ | Set-Content -Path $shim

Write-Host "nupm: installed. Add $binDir to your PATH, then run: nupm --version"
