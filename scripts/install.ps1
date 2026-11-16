#!/usr/bin/env pwsh
# install.ps1 - Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
#
#   iwr -useb https://github.com/novium/nupm/releases/latest/download/install.ps1 | iex
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under %LOCALAPPDATA%\.novium\nupm, and drops `nupm` launchers on PATH.
#
# Compatible with Windows PowerShell 5.1 and PowerShell 7+.
# NOTE: If execution policy blocks `iex`, run first:
#   Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
$ErrorActionPreference = "Stop"

# Older .NET Framework defaults to TLS 1.0/1.1, which the GitHub API rejects.
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

function Get-EnvDefault {
    param([string]$Name, [string]$Default)
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ([string]::IsNullOrEmpty($value)) { return $Default }
    return $value
}

$repo       = Get-EnvDefault "NOVIUM_REPO" "novium/nupm"
$repoUrl    = Get-EnvDefault "NOVIUM_REPO_URL" "https://github.com/$repo.git"
$installDir = Get-EnvDefault "NOVIUM_INSTALL_DIR" "$env:LOCALAPPDATA\.novium\nupm"
$binDir     = Get-EnvDefault "NOVIUM_BIN_DIR" "$env:LOCALAPPDATA\novium\bin"

Write-Host "nupm: checking for Python 3.10+..."
$py = $null
if (Get-Command python3 -ErrorAction SilentlyContinue) { $py = "python3" }
elseif (Get-Command python -ErrorAction SilentlyContinue) { $py = "python" }
if (-not $py) {
    throw "nupm: error: no python3/python on PATH. Install Python 3.10+ first."
}
$ver = & $py -c "import sys; print('.'.join(map(str, sys.version_info[:2])))"
if ($LASTEXITCODE -ne 0) {
    throw "nupm: error: could not determine the Python version."
}
$parts = $ver -split '\.'
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    throw "nupm: error: Python 3.10+ required (found $ver)."
}

# --- Try to fetch the latest release tarball from GitHub releases -----------
function Fetch-Release {
    Write-Host "nupm: checking for the latest release..."
    $tag = $null
    try {
        $release = Invoke-RestMethod `
            -Uri "https://api.github.com/repos/$repo/releases/latest" `
            -Headers @{ 'User-Agent' = 'nupm-installer' } `
            -TimeoutSec 15 `
            -ErrorAction Stop
        $tag = $release.tag_name
    } catch {
        Write-Warning "nupm: GitHub API request failed; trying git clone instead."
        return $false
    }
    if (-not $tag) {
        Write-Warning "nupm: could not determine the latest release tag; trying git clone instead."
        return $false
    }

    $url = "https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
    Write-Host "nupm: downloading release $tag..."
    $tmp = Join-Path $env:TEMP ("nupm-install-" + [guid]::NewGuid().ToString("N"))
    $archive = Join-Path $tmp "nupm.tar.gz"
    $src = Join-Path $tmp "src"
    try {
        New-Item -ItemType Directory -Force -Path $src | Out-Null

        Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing -TimeoutSec 60 -ErrorAction Stop

        # Expand-Archive cannot read .tar.gz on Windows PowerShell 5.1, so use Python's tarfile.
        & $py -W ignore::DeprecationWarning -c "import tarfile,sys; tarfile.open(sys.argv[1]).extractall(sys.argv[2])" $archive $src
        if ($LASTEXITCODE -ne 0) { throw "tar extraction failed" }

        # GitHub source tarballs wrap everything in a single <repo>-<tag>/ directory.
        # Move all of its children up so novium-upm.py lands at the root of $src.
        $items = @(Get-ChildItem -Force $src)
        if ($items.Count -eq 1 -and $items[0].PSIsContainer) {
            $wrapper = $items[0].FullName
            foreach ($child in @(Get-ChildItem -Force $wrapper)) {
                Move-Item -LiteralPath $child.FullName -Destination $src -Force
            }
            Remove-Item -LiteralPath $wrapper -Recurse -Force
        }

        if (-not (Test-Path -LiteralPath (Join-Path $src "novium-upm.py"))) {
            throw "release archive does not contain novium-upm.py"
        }

        if (Test-Path -LiteralPath $installDir) {
            Remove-Item -LiteralPath $installDir -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
        Move-Item -LiteralPath $src -Destination $installDir -Force
    } catch {
        Write-Warning ("nupm: release install failed ({0}); trying git clone instead." -f $_.Exception.Message)
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
        return $false
    }
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "nupm: installed release $tag -> $installDir"
    return $true
}

# --- Fall back to a shallow git clone ---------------------------------------
function Fetch-Git {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "nupm: error: git not found; cannot install without git or a GitHub release."
    }
    Write-Host "nupm: cloning $repoUrl -> $installDir"
    if (Test-Path -LiteralPath $installDir) {
        Remove-Item -LiteralPath $installDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
    & git clone --depth 1 $repoUrl $installDir
    if ($LASTEXITCODE -ne 0) {
        throw "nupm: error: git clone failed (exit code $LASTEXITCODE)."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $installDir "novium-upm.py"))) {
        throw "nupm: error: cloned repository does not contain novium-upm.py."
    }
    Write-Host "nupm: cloned -> $installDir"
    return $true
}

# --- Create the PATH launchers ----------------------------------------------
function Create-Shim {
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $entry = Join-Path $installDir "novium-upm.py"

    # Escape `$` with a backtick so the variables are written *literally* into the shims.
    $psShim = @"
#!/usr/bin/env powershell
& $py `"$entry`" `$args
exit `$LASTEXITCODE
"@
    # cmd.exe launcher so `nupm` also works outside PowerShell.
    $cmdShim = @"
@echo off
$py "$entry" %*
exit /b %ERRORLEVEL%
"@

    Set-Content -LiteralPath (Join-Path $binDir "nupm.ps1") -Value $psShim
    Set-Content -LiteralPath (Join-Path $binDir "nupm.cmd") -Value $cmdShim
    Set-Content -LiteralPath (Join-Path $binDir "nupm") -Value $psShim

    # The family CLI has its own entrypoint (novium.py).
    $familyEntry = Join-Path $installDir "novium.py"
    $familyPsShim = @"
#!/usr/bin/env powershell
& $py `"$familyEntry`" `$args
exit `$LASTEXITCODE
"@
    $familyCmdShim = @"
@echo off
$py "$familyEntry" %*
exit /b %ERRORLEVEL%
"@
    Set-Content -LiteralPath (Join-Path $binDir "novium.ps1") -Value $familyPsShim
    Set-Content -LiteralPath (Join-Path $binDir "novium.cmd") -Value $familyCmdShim
    Set-Content -LiteralPath (Join-Path $binDir "novium") -Value $familyPsShim
    Write-Host "nupm: launchers created in $binDir (nupm, novium)"
}

# --- Main -------------------------------------------------------------------
if (-not (Fetch-Release)) {
    [void](Fetch-Git)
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
    Write-Host "nupm: note: $binDir is not on your PATH - add it to your PowerShell profile."
}
