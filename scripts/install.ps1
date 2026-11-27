#!/usr/bin/env pwsh
# install.ps1 - Bootstrap installer for Novium Universal Package Manager (NUPM) on Windows.
#
#   iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.ps1 | iex
#
# Downloads the latest NUPM release from GitHub (falls back to a shallow git clone),
# installs it under %LOCALAPPDATA%\.novium\nupm, and drops nupm/novium/novium-upm
# launchers on PATH. The bin directory is persisted in the *user* PATH (registry),
# so it survives new shells, and is also added to the current session.
#
# Fresh PC with no Python? The self-contained release EXEs are downloaded instead
# and used as the launchers — no interpreter, git or file association required.
# Pass -Global (when run as a file) for a machine-wide install (needs elevation).
#
# Compatible with Windows PowerShell 5.1 and PowerShell 7+.
[CmdletBinding()]
param(
    [switch]$Global,
    [switch]$Yes,      # approve the all-in-one dependency setup without prompting
    [switch]$NoSetup,  # skip the final scan/install step entirely
    [switch]$NoPause,  # do not wait for Enter before closing (for automation)
    [switch]$Force     # overwrite/remove a previous installation without asking
)
$ErrorActionPreference = "Stop"
$force = $Force -or ([Environment]::GetEnvironmentVariable("NOVIUM_FORCE") -in @('1','true','yes','on'))

# Older .NET Framework defaults to TLS 1.0/1.1, which the GitHub API rejects.
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

function Get-EnvDefault {
    param([string]$Name, [string]$Default)
    $value = [Environment]::GetEnvironmentVariable($Name)
    if ([string]::IsNullOrEmpty($value)) { return $Default }
    return $value
}

$repo       = Get-EnvDefault "NOVIUM_REPO" "Invarisum/Novium-Universal-Package-Manager"
$repoUrl    = Get-EnvDefault "NOVIUM_REPO_URL" "https://github.com/$repo.git"
$installDir = Get-EnvDefault "NOVIUM_INSTALL_DIR" "$env:LOCALAPPDATA\.novium\nupm"
$binDir     = Get-EnvDefault "NOVIUM_BIN_DIR" "$env:LOCALAPPDATA\novium\bin"
if ($Global) {
    $programData = if ($env:ProgramData) { $env:ProgramData } else { "C:\ProgramData" }
    if (-not (Get-EnvDefault "NOVIUM_INSTALL_DIR" "")) {
        $installDir = Join-Path $programData "Novium\NUPM"
    }
    if (-not (Get-EnvDefault "NOVIUM_BIN_DIR" "")) {
        $binDir = Join-Path $programData "Novium\bin"
    }
}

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

# --- Make PowerShell profiles loadable on a restricted VM -------------------
function Enable-ProfileScripts {
    try {
        $policy = (Get-ExecutionPolicy -Scope CurrentUser -ErrorAction Stop).ToString()
        if ($policy -in @('Restricted', 'AllSigned', 'Undefined')) {
            Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force -ErrorAction Stop
            Write-Host "nupm: execution policy set to RemoteSigned (CurrentUser)."
        }
    } catch {
        Write-Warning "nupm: could not change execution policy: $($_.Exception.Message)"
        Write-Warning "nupm: run manually: Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser"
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

$candidates = @(
    @{ Command = 'python3'; Prefix = '' },
    @{ Command = 'python';  Prefix = '' },
    @{ Command = 'py';      Prefix = '-3' }
)

function Find-Python {
    $script:py = $null
    $script:pyPrefix = ""
    Write-Host "nupm: checking for Python 3.10+..."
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
            $script:py = $candidate.Command
            $script:pyPrefix = $candidate.Prefix
            break
        }
    }
    return ($null -ne $script:py)
}

# Last resort when no Python exists and the self-contained EXEs cannot be
# downloaded: install Python with winget, after one approval prompt.
function Install-Python {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return $false }
    $approve = $Yes -or $force
    if (-not $approve -and [Environment]::UserInteractive -and $Host.Name -eq "ConsoleHost") {
        $answer = Read-Host "nupm: Python 3.10+ is missing. Install it with winget now? [Y/n]"
        $approve = [string]::IsNullOrWhiteSpace($answer) -or $answer -match '^(y|yes)$'
    }
    if (-not $approve) { return $false }
    Write-Host "nupm: installing Python 3.12 (user scope)..."
    & winget install --id Python.Python.3.12 --scope user --silent `
        --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "nupm: winget could not install Python."
        return $false
    }
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not [string]::IsNullOrWhiteSpace($userPath)) { $env:PATH = "$userPath;$env:PATH" }
    return (Find-Python)
}

Enable-ProfileScripts
[void](Find-Python)

# --- Provision a private Python runtime with the installer ------------------
# The self-contained EXEs already bundle Python for running NUPM, but a source
# install (and shell profiles) still need a real interpreter. When the machine
# has none, download the official embeddable runtime next to the installation
# and use its absolute path everywhere — no bare `python`, no PATH dependency.
function Install-BundledPython {
    $version = if ($env:NOVIUM_PYTHON_VERSION) { $env:NOVIUM_PYTHON_VERSION } else { "3.12.9" }
    $url = "https://www.python.org/ftp/python/$version/python-$version-embed-amd64.zip"
    $dest = Join-Path $installDir "Python"
    $tmp = Join-Path $env:TEMP ("nupm-python-" + [guid]::NewGuid().ToString("N") + ".zip")
    Write-Host "nupm: downloading private Python $version ..."
    try {
        $iwr = @{ Uri = $url; OutFile = $tmp; TimeoutSec = 300; ErrorAction = 'Stop' }
        if ($PSVersionTable.PSVersion.Major -lt 6) { $iwr['UseBasicParsing'] = $true }
        Invoke-WebRequest @iwr
        if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        Expand-Archive -LiteralPath $tmp -DestinationPath $dest -Force
        $exe = Join-Path $dest "python.exe"
        if (-not (Test-Path -LiteralPath $exe)) { return $false }
        $script:py = $exe
        $script:pyPrefix = ""
        Write-Host "nupm: private Python installed at $exe"
        return $true
    } catch {
        Write-Warning "nupm: could not download private Python: $($_.Exception.Message)"
        return $false
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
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

# --- Fresh-PC fallback: self-contained release executables ------------------
# A blank PC has no Python, no git and possibly no curl. The published
# nupm.exe/novium.exe bundle their own interpreter, so they are the only
# launcher pair that can work with absolutely nothing preinstalled.
function Fetch-Frozen {
    Write-Host "nupm: no Python found; downloading self-contained executables..."
    $base = "https://github.com/$repo/releases/latest/download"
    New-Item -ItemType Directory -Force -Path $installDir | Out-Null
    foreach ($name in @('nupm.exe', 'novium.exe')) {
        $target = Join-Path $installDir $name
        $iwr = @{ Uri = "$base/$name"; OutFile = $target; TimeoutSec = 120; ErrorAction = 'Stop' }
        if ($PSVersionTable.PSVersion.Major -lt 6) { $iwr['UseBasicParsing'] = $true }
        try {
            Invoke-WebRequest @iwr
        } catch {
            Write-Warning "nupm: could not download $name ($($_.Exception.Message))."
            return $false
        }
        if (-not (Test-Path -LiteralPath $target)) { return $false }
    }
    # The native fast client is bundled in releases; if a tag predates it,
    # Python remains the fallback.
    try {
        $fast = Join-Path $installDir 'nupm-fast.exe'
        Invoke-WebRequest -Uri "$base/nupm-fast.exe" -OutFile $fast -TimeoutSec 60 `
            -ErrorAction Stop -UseBasicParsing
    } catch {
        Write-Warning "nupm: native fast client unavailable; using Python fallback."
    }
    Write-Host "nupm: downloaded self-contained executables -> $installDir"
    return $true
}

# --- Create the PATH launchers ----------------------------------------------
$script:UseFrozen = $false

function Write-Launchers {
    param([string]$Name, [string]$EntryPath, [string]$ExePath = "")

    if ($ExePath) {
        $fastPrefix = ""
        if (Test-Path -LiteralPath (Join-Path $binDir "nupm-fast.exe")) {
            $fastPrefix = @"
if exist "%~dp0nupm-fast.exe" (
  "%~dp0nupm-fast.exe" %*
  if errorlevel 3 goto python
  exit /b %ERRORLEVEL%
)
:python
"@
        }
        $psShim = @"
& "$ExePath" @args
exit `$LASTEXITCODE
"@
        $cmdShim = @"
@echo off
$fastPrefix"$ExePath" %*
exit /b %ERRORLEVEL%
"@
    } else {
        # Embed an absolute interpreter path: a bare `python` fails on PCs
        # where it is not on PATH (the original fresh-PC failure mode).
        $pyExe = (Get-Command $py).Source
        $prefix = ""
        if ($pyPrefix) { $prefix = "$pyPrefix " }
        $psShim = @"
& "$pyExe" $prefix`"$EntryPath`" @args
exit `$LASTEXITCODE
"@
        $cmdShim = @"
@echo off
"$pyExe" $prefix"$EntryPath" %*
exit /b %ERRORLEVEL%
"@
    }

    Set-Content -LiteralPath (Join-Path $binDir "$Name.ps1") -Value $psShim -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $binDir "$Name.cmd") -Value $cmdShim -Encoding ASCII
}

function Create-Shim {
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    if ($script:UseFrozen) {
        $nupmExe = Join-Path $binDir "nupm.exe"
        $noviumExe = Join-Path $binDir "novium.exe"
        Copy-Item -LiteralPath (Join-Path $installDir "nupm.exe") -Destination $nupmExe -Force
        Copy-Item -LiteralPath (Join-Path $installDir "novium.exe") -Destination $noviumExe -Force
        $fastSrc = Join-Path $installDir "nupm-fast.exe"
        if (Test-Path -LiteralPath $fastSrc) {
            Copy-Item -LiteralPath $fastSrc -Destination (Join-Path $binDir "nupm-fast.exe") -Force
        }
        Write-Launchers -Name "nupm"       -EntryPath "" -ExePath $nupmExe
        Write-Launchers -Name "novium"     -EntryPath "" -ExePath $noviumExe
        Write-Launchers -Name "novium-upm" -EntryPath "" -ExePath $nupmExe
    } else {
        Write-Launchers -Name "nupm"       -EntryPath (Join-Path $installDir "novium-upm.py")
        Write-Launchers -Name "novium-upm" -EntryPath (Join-Path $installDir "novium-upm.py")
        Write-Launchers -Name "novium"     -EntryPath (Join-Path $installDir "novium.py")
    }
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

    # Persist to the registry so new shells/processes see it. -Global uses the
    # machine PATH (requires elevation); the default stays per-user.
    $scope = if ($Global) { "Machine" } else { "User" }
    try {
        $savedPath = [Environment]::GetEnvironmentVariable("Path", $scope)
        if ($null -eq $savedPath) { $savedPath = "" }
        $entries = @($savedPath -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $already = $false
        foreach ($p in $entries) {
            if ([string]::Equals($p.TrimEnd('\', '/'), $normalized, [StringComparison]::OrdinalIgnoreCase)) {
                $already = $true
                break
            }
        }
        if ($already) {
            Write-Host "nupm: $normalized is already on your $($scope.ToLower()) PATH."
        } else {
            $newPath = (@($normalized) + $entries) -join ';'
            [Environment]::SetEnvironmentVariable("Path", $newPath, $scope)
            Write-Host "nupm: added $normalized to your $($scope.ToLower()) PATH (new shells will see it)."
        }
    } catch {
        Write-Warning "nupm: could not persist PATH to the $($scope.ToLower()) environment: $($_.Exception.Message)"
        Write-Warning "nupm: add $normalized to your PATH manually."
    }
}

# --- Make `nupm` resolvable in shells that are already open -----------------
function Ensure-CommandVisible {
    $entries = @($env:PATH -split ';' | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') })
    $targets = @(
        (Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps"),
        (Join-Path $HOME ".local\bin")
    )
    foreach ($target in $targets) {
        if ($entries -notcontains $target.TrimEnd('\')) { continue }
        try {
            New-Item -ItemType Directory -Force -Path $target | Out-Null
            foreach ($file in Get-ChildItem -LiteralPath $binDir -File) {
                Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $target $file.Name) -Force -ErrorAction SilentlyContinue
            }
            Write-Host "nupm: launchers also installed to $target (already on PATH)."
            return
        } catch {
            # A locked-down VM may refuse this directory; the PATH entry still works.
        }
    }
    Write-Host "nupm: open a new terminal, or add $binDir to your PATH manually."
}

# --- Register nupm inside PowerShell ----------------------------------------
function Register-PowerShell {
    $launcher = Join-Path $binDir "nupm.cmd"
    if (-not (Test-Path -LiteralPath $launcher)) { return }

    Enable-ProfileScripts

    # Always use "installed PATH shims" mode. Source-checkout mode would embed a
    # bare `python` call in the profile, which fails on machines without Python.
    foreach ($name in @('powershell', 'pwsh')) {
        & $launcher shell init $name --install *> $null
    }
    Write-Host "nupm: PowerShell profile registered (restart the shell to load it)."
}

# --- Finish the machine in one approved step --------------------------------
function Complete-Setup {
    $launcher = Join-Path $binDir "nupm.cmd"
    if ($NoSetup -or -not (Test-Path -LiteralPath $launcher)) { return }

    $approve = $Yes -or $force
    if (-not $approve -and [Environment]::UserInteractive -and $Host.Name -eq "ConsoleHost") {
        Write-Host ""
        $answer = Read-Host "nupm: scan this PC and install missing tools now? [Y/n]"
        $approve = [string]::IsNullOrWhiteSpace($answer) -or $answer -match '^(y|yes)$'
    }
    if ($approve) {
        Write-Host "nupm: scanning and installing missing tools..."
        & $launcher setup --yes --no-register
        Write-Host "nupm: setup complete. Run 'nupm doctor' any time."
    } else {
        Write-Host "nupm: skipped dependency setup. Run 'nupm setup' whenever you're ready."
    }
}

# --- Main -------------------------------------------------------------------
if ($force) {
    foreach ($target in @($installDir, $binDir)) {
        if (Test-Path -LiteralPath $target) {
            Write-Host "nupm: force: removing previous installation at $target"
            Remove-Item -LiteralPath $target -Recurse -Force
        }
    }
}

if (-not $py) {
    # No interpreter: prefer self-contained release binaries; if those are not
    # published yet, offer to install Python with winget and install from source.
    if (Fetch-Frozen) {
        $script:UseFrozen = $true
    } elseif (Install-BundledPython) {
        if (-not (Fetch-Release) -and -not (Fetch-Git)) {
            throw "nupm: error: Python installed but NUPM could not be downloaded or cloned."
        }
    } elseif (Install-Python) {
        if (-not (Fetch-Release) -and -not (Fetch-Git)) {
            throw "nupm: error: Python installed but NUPM could not be downloaded or cloned."
        }
    } else {
        throw "nupm: error: no Python 3.10+ found; install it from https://www.python.org/downloads/ and re-run this installer."
    }
} elseif (-not (Fetch-Release)) {
    if (-not (Fetch-Git)) {
        throw "nupm: error: could not download or clone NUPM."
    }
}
Create-Shim
Add-ToPath -Dir $binDir
Ensure-CommandVisible
Register-PowerShell

# Smoke-test the launchers before declaring success.
foreach ($name in @('nupm', 'novium')) {
    $launcher = Join-Path $binDir "$name.cmd"
    & $launcher --version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "nupm: error: $name launcher failed its smoke test."
    }
}

# One approval at the end finishes the whole machine setup.
Complete-Setup

Write-Host ""
& (Join-Path $binDir "nupm.cmd") daemon start *> $null

Write-Host "nupm: installed successfully."
Write-Host "  Launchers: $binDir\nupm.ps1, $binDir\nupm.cmd, $binDir\novium.ps1, $binDir\novium.cmd"
Write-Host "             $binDir\novium-upm.ps1, $binDir\novium-upm.cmd"
Write-Host "  Open a new shell, then run these essentials:"
Write-Host "    nupm --version              # verify NUPM"
Write-Host "    nupm doctor                 # check tools, PATH and shell integration"
Write-Host "    nupm i python 3.13.2        # install a pinned tool"
Write-Host "    nupm setup --dry-run        # preview missing dependencies"
Write-Host "    nupm help all               # every command"
Write-Host ""

# A double-clicked installer closes its console immediately on exit; hold it
# open so the messages above can be read. Automation can pass -NoPause.
if (-not $NoPause -and [Environment]::UserInteractive -and $Host.Name -eq "ConsoleHost") {
    try { Read-Host "nupm: press Enter to close this window" } catch { }
}
