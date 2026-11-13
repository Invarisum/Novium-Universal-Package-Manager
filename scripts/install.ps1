#!/usr/bin/env pwsh
# install.ps1 — Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
#
#   iwr -useb https://github.com/novium/nupm/releases/latest/download/install.ps1 | iex
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under %LOCALAPPDATA%\.novium\nupm, and drops a `nupm` shim on PATH.
#
# NOTE: If PowerShell execution policy blocks this script, run first:
#   Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
$ErrorActionPreference = "Stop"

$repo   = $env:NOVIUM_REPO   -ne $null ? $env:NOVIUM_REPO   : "novium/nupm"
$repoUrl= $env:NOVIUM_REPO_URL -ne $null ? $env:NOVIUM_REPO_URL : "https://github.com/$repo.git"
$installDir = $env:NOVIUM_INSTALL_DIR -ne $null ? $env:NOVIUM_INSTALL_DIR : "$env:LOCALAPPDATA\.novium\nupm"
$binDir   = $env:NOVIUM_BIN_DIR   -ne $null ? $env:NOVIUM_BIN_DIR   : "$env:LOCALAPPDATA\novium\bin"

Write-Host "nupm: checking for Python 3.10+..."
$py = if (Get-Command python3 -ErrorAction SilentlyContinue) { "python3" }
      elseif (Get-Command python -ErrorAction SilentlyContinue) { "python" }
      else { $null }
if (-not $py) {
    Write-Error "nupm: error: no python3/python on PATH. Install Python 3.10+ first." -Category ResourceUnavailable
    exit 127
}
$ver = & $py -c "import sys; print('.'.join(map(str, sys.version_info[:2])))"
$parts = $ver -split '\.'
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    Write-Error "nupm: error: Python 3.10+ required (found $ver)" -Category ResourceUnavailable
    exit 127
}

# --- Try to fetch the latest release tarball from GitHub releases -----------
function Fetch-Release {
    Write-Host "nupm: checking for latest release..."
    $tag = $null
    try {
        # Prefer Invoke-WebRequest (always available on Windows PowerShell)
        $resp = Invoke-WebRequest -Uri "https://api.github.com/repos/$repo/releases/latest" -UseBasicParsing -ErrorAction Stop
        $tag = ($resp.Content | Select-String '"tag_name"\s*:\s*"([^"]+)"' | ForEach-Object { $_.Matches.Groups[1].Value })[0]
    } catch {
        Write-Warning "nupm: GitHub API request failed; falling back to git clone."
        return $false
    }
    if (-not $tag) {
        Write-Warning "nupm: could not parse release tag; falling back to git clone."
        return $false
    }

    $url = "https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
    Write-Host "nupm: downloading release $tag..."
    $tmp = Join-Path $env:TEMP ("nupm-install-" + [guid]::NewGuid().ToString("N"))
    $archive = Join-Path $tmp "nupm.tar.gz"
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    try {
        Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing -ErrorAction Stop
    } catch {
        Write-Warning "nupm: release download failed; falling back to git clone."
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        return $false
    }

    # Extract using Python's tarfile (Expand-Archive doesn't handle .tar.gz on PS 5.1)
    $src = Join-Path $tmp "src"
    New-Item -ItemType Directory -Force -Path $src | Out-Null
    try {
        & $py -c "import tarfile,sys; tarfile.open(sys.argv[1]).extractall(sys.argv[2])" $archive $src
    } catch {
        Write-Error "nupm: failed to extract release archive." -Category RuntimeError
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        return $false
    }

    # GitHub tarballs contain a top-level repo-tag/ folder; flatten it
    $top = Get-ChildItem -Path $src | Select-Object -First 1
    if ($top -and $top.PSIsContainer) {
        $inner = Get-ChildItem -Path $top.FullName | Select-Object -First 1
        if ($inner -and $inner.PSIsContainer) {
            $flattened = Join-Path $tmp "flattened"
            Move-Item -Path $inner.FullName -Destination $flattened -Force
            Remove-Item -Recurse -Force $src -ErrorAction SilentlyContinue
            Move-Item -Path $flattened -Destination $src -Force
        }
    }

    if (Test-Path $installDir) { Remove-Item -Recurse -Force $installDir -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
    Move-Item -Path $src -Destination $installDir -Force
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    Write-Host "nupm: installed release $tag -> $installDir"
    return $true
}

# --- Fall back to a shallow git clone ---------------------------------------
function Fetch-Git {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Error "nupm: error: git not found; cannot install without git or a release download." -Category ResourceUnavailable
        return $false
    }
    Write-Host "nupm: cloning $repoUrl -> $installDir"
    if (Test-Path $installDir) { Remove-Item -Recurse -Force $installDir -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
    try {
        & git clone --depth 1 $repoUrl $installDir
    } catch {
        Write-Error "nupm: error: git clone failed." -Category RuntimeError
        return $false
    }
    Write-Host "nupm: cloned -> $installDir"
    return $true
}

# --- Create the PATH shim ---------------------------------------------------
function Create-Shim {
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $shim = Join-Path $binDir "nupm.ps1"
    @"
#!/usr/bin/env pwsh
& python "`"$installDir\novium-upm.py`"` \$args
exit \$LASTEXITCODE
"@ | Set-Content -Path $shim

    # Also create a plain `nupm` shim without .ps1 suffix
    $plain = Join-Path $binDir "nupm"
    if (-not (Test-Path $plain)) {
        New-Item -ItemType File -Path $plain -Force | Out-Null
        @"
#!/usr/bin/env pwsh
& python "`"$installDir\novium-upm.py`"` \$args
exit \$LASTEXITCODE
"@ | Set-Content -Path $plain
    }
    Write-Host "nupm: shim created at $binDir"
}

# --- Main -------------------------------------------------------------------
try {
    if (-not (Fetch-Release)) -and (-not (Fetch-Git)) {
        Write-Error "nupm: error: could not download or clone NUPM." -Category RuntimeError
        exit 1
    }
    Create-Shim

    Write-Host ""
    Write-Host "nupm: installed successfully."
    Write-Host "  Add $binDir to your PATH, then run:"
    Write-Host "    nupm --version"
    Write-Host "    nupm init my-app --kind lang"
    Write-Host ""
    $paths = ($env:PATH -split ';')
    if ($paths -notcontains $binDir) {
        Write-Host "nupm: note: $binDir is not on your PATH — add it to your PowerShell profile."
    }
} catch {
    Write-Error "nupm: error: $($_.Exception.Message)" -Category RuntimeError
    exit 1
}
