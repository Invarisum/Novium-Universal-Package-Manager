#!/usr/bin/env pwsh
# install.ps1 - Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
#
#   iwr -useb https://github.com/novium/nupm/releases/latest/download/install.ps1 | iex
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under %LOCALAPPDATA%\.novium\nupm, and drops nupm/novium/novium-upm
# launchers on PATH. The bin directory is persisted in the *user* PATH (registry),
# so it survives new shells, and is also added to the current session.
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

# Normalize overrides to absolute paths (GetFullPath also resolves relative paths).
try {
    $installDir = [IO.Path]::GetFullPath($installDir)
    $binDir     = [IO.Path]::GetFullPath($binDir)
} catch {
    throw "nupm: error: could not resolve NOVIUM_INSTALL_DIR/NOVIUM_BIN_DIR: $($_.Exception.Message)"
}

# --- Native-command helper ---------------------------------------------------
# In Windows PowerShell 5.1, a native command writing to stderr while
# $ErrorActionPreference = "Stop" becomes a terminating NativeCommandError.
# Relax the preference for the duration of the call and capture stdout only.
function Invoke-Native {
    param([string]$Command, [string[]]$Arguments)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $Command @Arguments 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    return [pscustomobject]@{
        Code   = $code
        Output = [string]($output | Select-Object -First 1)
    }
}

# --- Locate a Python 3.10+ interpreter --------------------------------------
function Get-PythonVersion {
    param([string]$Command, [string]$Prefix)
    $pyArgs = @()
    if (-not [string]::IsNullOrEmpty($Prefix)) { $pyArgs += $Prefix }
    # Use single quotes inside the Python snippet: PS 5.1 mangles embedded
    # double quotes when passing native-command arguments.
    $pyArgs += @('-c', "import sys; print('.'.join(map(str, sys.version_info[:2])))")
    $result = Invoke-Native -Command $Command -Arguments $pyArgs
    if ($result.Code -ne 0 -or [string]::IsNullOrWhiteSpace($result.Output)) { return $null }
    return $result.Output
}

Write-Host "nupm: checking for Python 3.10+..."
$py = $null
$pyPrefix = ""
$candidates = @(
    @{ Command = 'python3'; Prefix = '' },
    @{ Command = 'python';  Prefix = '' },
    @{ Command = 'py';      Prefix = '-3' }
)
foreach ($candidate in $candidates) {
    if (-not (Get-Command $candidate.Command -ErrorAction SilentlyContinue)) { continue }
    $ver = Get-PythonVersion -Command $candidate.Command -Prefix $candidate.Prefix
    if (-not $ver) { continue }
    $parts = $ver.Trim() -split '\.'
    $major = 0
    $minor = 0
    [void][int]::TryParse($parts[0], [ref]$major)
    if ($parts.Count -gt 1) { [void][int]::TryParse($parts[1], [ref]$minor) }
    if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10)) {
        $py = $candidate.Command
        $pyPrefix = $candidate.Prefix
        break
    }
}
if (-not $py) {
    throw "nupm: error: Python 3.10+ not found on PATH (tried python3, python, py -3)."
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

        # -UseBasicParsing is required on 5.1 and a no-op on 7+ (passing it explicitly
        # keeps a single code path working on both).
        $iwr = @{ Uri = $url; OutFile = $archive; TimeoutSec = 60; ErrorAction = 'Stop' }
        if ($PSVersionTable.PSVersion.Major -lt 6) { $iwr['UseBasicParsing'] = $true }
        Invoke-WebRequest @iwr

        # Expand-Archive cannot read .tar.gz on Windows PowerShell 5.1, so use Python's
        # tarfile. The 'data' filter (3.12+) rejects absolute paths and '..' traversal.
        # Validate members ourselves on every supported Python (3.10+): the
        # 'data' filter only exists on 3.12+, and the legacy extractall is
        # vulnerable to absolute paths, '..' traversal and unsafe links.
        $extractCode = @"
import os, sys, tarfile
archive, dest = sys.argv[1], sys.argv[2]
root = os.path.realpath(dest)
with tarfile.open(archive) as tf:
    for m in tf.getmembers():
        name = m.name.replace('\\', '/')
        parts = [p for p in name.split('/') if p not in ('', '.')]
        target = os.path.realpath(os.path.join(root, *parts))
        if (not parts or '..' in parts or os.path.isabs(name)
                or m.issym() or m.islnk() or not (m.isfile() or m.isdir())
                or os.path.commonpath([root, target]) != root):
            raise SystemExit('unsafe archive member: ' + m.name)
    kwargs = {'filter': 'data'} if sys.version_info >= (3, 12) else {}
    tf.extractall(dest, **kwargs)
"@
        $pyArgs = @()
        if ($pyPrefix) { $pyArgs += $pyPrefix }
        $pyArgs += @('-c', $extractCode, $archive, $src)
        $result = Invoke-Native -Command $py -Arguments $pyArgs
        if ($result.Code -ne 0) { throw "tar extraction failed" }

        # GitHub source tarballs wrap everything in a single <repo>-<tag>/ directory.
        # Move all of its children up so the entry points land at the root of $src.
        $items = @(Get-ChildItem -Force $src)
        if ($items.Count -eq 1 -and $items[0].PSIsContainer) {
            $wrapper = $items[0].FullName
            foreach ($child in @(Get-ChildItem -Force $wrapper)) {
                Move-Item -LiteralPath $child.FullName -Destination $src -Force
            }
            Remove-Item -LiteralPath $wrapper -Recurse -Force
        }

        # v1.1 ships two entry points; both must be present for the launchers to work.
        foreach ($entry in @('novium-upm.py', 'novium.py')) {
            if (-not (Test-Path -LiteralPath (Join-Path $src $entry))) {
                throw "release archive does not contain $entry"
            }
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
    # Clone into a staging directory first: a failed clone must not destroy a
    # working installation.
    $stage = Join-Path $env:TEMP ("nupm-clone-" + [guid]::NewGuid().ToString("N"))
    try {
        $result = Invoke-Native -Command 'git' -Arguments @('clone', '--depth', '1', $repoUrl, $stage)
        if ($result.Code -ne 0) {
            throw "nupm: error: git clone failed (exit code $($result.Code))."
        }
        foreach ($entry in @('novium-upm.py', 'novium.py')) {
            if (-not (Test-Path -LiteralPath (Join-Path $stage $entry))) {
                throw "nupm: error: cloned repository is missing $entry."
            }
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $installDir -Parent) | Out-Null
        if (Test-Path -LiteralPath $installDir) {
            Remove-Item -LiteralPath $installDir -Recurse -Force
        }
        Move-Item -LiteralPath $stage -Destination $installDir -Force
    } catch {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
    Write-Host "nupm: cloned -> $installDir"
    return $true
}

# --- Create the PATH launchers ----------------------------------------------
function Write-Launchers {
    param([string]$Name, [string]$EntryPath)

    $prefix = ""
    if ($pyPrefix) { $prefix = "$pyPrefix " }

    # Backticks keep $args / $LASTEXITCODE literal in the generated .ps1 file.
    $psShim = @"
#!/usr/bin/env powershell
& $py $prefix`"$EntryPath`" `$args
exit `$LASTEXITCODE
"@
    # The .cmd launcher lets the tool work outside PowerShell (cmd.exe, etc.).
    $cmdShim = @"
@echo off
$py $prefix"$EntryPath" %*
exit /b %ERRORLEVEL%
"@

    Set-Content -LiteralPath (Join-Path $binDir "$Name.ps1") -Value $psShim -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $binDir "$Name.cmd") -Value $cmdShim -Encoding ASCII
}

function Create-Shim {
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    Write-Launchers -Name "nupm"       -EntryPath (Join-Path $installDir "novium-upm.py")
    Write-Launchers -Name "novium-upm" -EntryPath (Join-Path $installDir "novium-upm.py")
    Write-Launchers -Name "novium"     -EntryPath (Join-Path $installDir "novium.py")
    Write-Host "nupm: launchers created in $binDir (nupm, novium, novium-upm)"
}

# --- Persist the bin directory on PATH (idempotent) -------------------------
function Add-ToPath {
    param([string]$Dir)

    $normalized = $Dir.TrimEnd('\', '/')
    if ([string]::IsNullOrWhiteSpace($normalized)) { return }

    # Current session (so `nupm` resolves immediately when run via iex).
    $sessionHasIt = $false
    foreach ($p in @($env:PATH -split ';')) {
        if ([string]::Equals($p.TrimEnd('\', '/'), $normalized, [StringComparison]::OrdinalIgnoreCase)) {
            $sessionHasIt = $true
            break
        }
    }
    if (-not $sessionHasIt) { $env:PATH = "$normalized;$env:PATH" }

    # Persist to the user PATH in the registry so new shells/processes see it.
    try {
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        if ($null -eq $userPath) { $userPath = "" }
        $entries = @($userPath -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $already = $false
        foreach ($p in $entries) {
            if ([string]::Equals($p.TrimEnd('\', '/'), $normalized, [StringComparison]::OrdinalIgnoreCase)) {
                $already = $true
                break
            }
        }
        if ($already) {
            Write-Host "nupm: $normalized is already on your user PATH."
        } else {
            $newPath = (@($entries) + $normalized) -join ';'
            [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
            Write-Host "nupm: added $normalized to your user PATH (new shells will see it)."
        }
    } catch {
        Write-Warning "nupm: could not persist PATH to the user environment: $($_.Exception.Message)"
        Write-Warning "nupm: add $normalized to your PATH manually."
    }
}

# --- Main -------------------------------------------------------------------
if (-not (Fetch-Release)) {
    if (-not (Fetch-Git)) {
        throw "nupm: error: could not download or clone NUPM."
    }
}
Create-Shim
Add-ToPath -Dir $binDir

# Smoke-test the launchers before declaring success.
foreach ($name in @('nupm', 'novium')) {
    $launcher = Join-Path $binDir "$name.cmd"
    & $launcher --version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "nupm: error: $name launcher failed its smoke test."
    }
}

Write-Host ""
Write-Host "nupm: installed successfully."
Write-Host "  Launchers: $binDir\nupm.ps1, $binDir\nupm.cmd, $binDir\novium.ps1, $binDir\novium.cmd"
Write-Host "             $binDir\novium-upm.ps1, $binDir\novium-upm.cmd"
Write-Host "  Open a new shell, then run:"
Write-Host "    nupm --version"
Write-Host "    novium --version"
Write-Host ""
