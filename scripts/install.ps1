#!/usr/bin/env pwsh
# install.ps1 — Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
#
#   iwr -useb https://github.com/novium/nupm/releases/latest/download/install.ps1 | iex
#
# Downloads the latest NUPM release (or falls back to a shallow git clone),
# installs it under %LOCALAPPDATA%\.novium\nupm, and drops a `nupm` shim on PATH.
$ErrorActionPreference = "Stop"

$repo   = $env:NOVIUM_REPO   -ne $null ? $env:NOVIUM_REPO   : "novium/nupm"
$repoUrl= $env:NOVIUM_REPO_URL -ne $null ? $env:NOVIUM_REPO_URL : "https://github.com/$repo.git"
$installDir = $env:NOVIUM_INSTALL_DIR -ne $null ? $env:NOVIUM_INSTALL_DIR : "$env:LOCALAPPDATA\.novium\nupm"
$binDir   = $env:NOVIUM_BIN_DIR   -ne $null ? $env:NOVIUM_BIN_DIR   : "$env:LOCALAPPDATA\novium\bin"
$apiBase  = "https://api.github.com/repos/$repo"

function Test-Python {
    $py = if (Get-Command python3 -ErrorAction SilentlyContinue) { "python3" }
          elseif (Get-Command python -ErrorAction SilentlyContinue) { "python" }
          else { $null }
    if (-not $py) {
        Write-Error "nupm: no python3/python on PATH. Install Python 3.10+ first." -Category ResourceUnavailable
        exit 127
    }
    $ver = & $py -c "import sys; print('.'.join(map(str, sys.version_info[:2])))"
    $major,$minor = $ver -split '\.'
    if ([int]$major -lt 3 -or ([int]$major -eq 3 -and [int]$minor -lt 10)) {
        Write-Error "nupm: Python 3.10+ required (found $ver)" -Category ResourceUnavailable
        exit 127
    }
    return $py
}

# Try to fetch the latest release tarball from GitHub releases.
function Fetch-Release($py) {
    if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue) -and
        -not (Get-Command Invoke-WebRequest -ErrorAction SilentlyContinue)) {
        Write-Warning "nupm: neither curl nor Invoke-WebRequest available; falling back to git clone."
        return $false
    }
    $tag = $null
    try {
        if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
            $raw = & curl.exe -fsS "${apiBase}/releases/latest" 2>$null
            $tag = ($raw | Select-String '"tag_name"\s*:\s*"([^"]+)"' | ForEach-Object { $_.Matches.Groups[1].Value })[0]
        } else {
            $raw = Invoke-WebRequest -Uri "${apiBase}/releases/latest" -UseBasicParsing -ErrorAction Stop
            $tag = ($raw.Content | Select-String '"tag_name"\s*:\s*"([^"]+)"' | ForEach-Object { $_.Matches.Groups[1].Value })[0]
        }
    } catch {
        $tag = $null
    }
    if (-not $tag) { return $false }

    $url = "https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
    Write-Host "nupm: downloading release $tag from GitHub..."
    $tmp = Join-Path $env:TEMP ("nupm-install-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $archive = Join-Path $tmp "nupm.tar.gz"
    try {
        if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
            & curl.exe -fsSL "$url" -o $archive
        } else {
            Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing
        }
    } catch {
        Write-Warning "nupm: release download failed; falling back to git clone."
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        return $false
    }

    $src = Join-Path $tmp "src"
    New-Item -ItemType Directory -Force -Path $src | Out-Null
    # Expand the tarball (PowerShell 7+ has Expand-Archive; fall back to python for .tar.gz)
    try {
        Expand-Archive -Path $archive -DestinationPath $src -Force
    } catch {
        & $py -c "import tarfile,sys; tarfile.open(sys.argv[1]).extractall(sys.argv[2])" $archive $src
    }
    # tar.gz of a GitHub tag contains a top-level repo-tag/ folder; flatten it.
    $top = Get-ChildItem -Path $src | Select-Object -First 1
    if ($top -and $top.PSIsContainer -and (Get-ChildItem -Path $top.FullName).Count -eq 1 -and
        (Get-ChildItem -Path $top.FullName | Select-Object -First 1).PSIsContainer) {
        $inner = Get-ChildItem -Path $top.FullName | Select-Object -First 1
        Move-Item -Path $inner.FullName -Destination (Join-Path $tmp "flattened")
        Remove-Item -Recurse -Force $src
        Move-Item -Path (Join-Path $tmp "flattened") -Destination $src
    }

    if (Test-Path $installDir) { Remove-Item -Recurse -Force $installDir -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
    Move-Item -Path $src -Destination $installDir
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    Write-Host "nupm: installed release $tag -> $installDir"
    return $true
}

# Fall back to a shallow git clone.
function Fetch-Git {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Error "nupm: git not found; cannot install without git or a release download." -Category ResourceUnavailable
        exit 1
    }
    Write-Host "nupm: cloning $repoUrl -> $installDir"
    if (Test-Path $installDir) { Remove-Item -Recurse -Force $installDir -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
    & git clone --depth 1 $repoUrl $installDir
    Write-Host "nupm: cloned -> $installDir"
}

function Create-Shim {
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    $shim = Join-Path $binDir "nupm.ps1"
    @"
#!/usr/bin/env pwsh
& python "$installDir\novium-upm.py" \$args
exit \$LASTEXITCODE
"@ | Set-Content -Path $shim
    # Also create a plain `nupm` shim without .ps1 suffix where possible.
    $plain = Join-Path $binDir "nupm"
    if (-not (Test-Path $plain)) {
        New-Item -ItemType File -Path $plain -Force | Out-Null
        @"
#!/usr/bin/env pwsh
& python "$installDir\novium-upm.py" \$args
exit \$LASTEXITCODE
"@ | Set-Content -Path $plain
    }
}

function Add-To-Path-Notice {
    $paths = ($env:PATH -split ';')
    if ($paths -notcontains $binDir) {
        Write-Host "nupm: ($binDir is not on your PATH — add it to your PowerShell profile.)"
    }
}

try {
    $py = Test-Python
    if (-not (Fetch-Release $py)) {
        Fetch-Git
    }
    Create-Shim
    Write-Host ""
    Write-Host "nupm: installed. Add $binDir to your PATH, then run:"
    Write-Host "  nupm --version"
    Write-Host "  nupm init my-app --kind lang"
    Write-Host ""
    Add-To-Path-Notice
} catch {
    Write-Error $_.Exception.Message
    exit 1
}
