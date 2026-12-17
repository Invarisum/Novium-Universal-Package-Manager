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
    [switch]$KeepOldPython,  # skip the old-Python report entirely
    [switch]$RemoveOldPython,  # opt-in: offer to uninstall older winget Pythons
    [switch]$Uninstall,  # remove NUPM itself (dirs, PATH, profile snippet, registry)
    [switch]$Force     # overwrite/remove a previous installation without asking
)
$ErrorActionPreference = "Stop"
$force = $Force -or ([Environment]::GetEnvironmentVariable("NOVIUM_FORCE") -in @('1','true','yes','on'))

# Older .NET Framework defaults to TLS 1.0/1.1, which the GitHub API rejects.
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
# Where the runtime supports it, prefer TLS 1.3 (PowerShell 7+ / .NET 5+).
try {
    $tls13 = [Net.SecurityProtocolType]::Tls13
    [Net.ServicePointManager]::SecurityProtocol = `
        [Net.ServicePointManager]::SecurityProtocol -bor $tls13
} catch { }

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

# --- Self-uninstall -----------------------------------------------------------
# `.\install.ps1 -Uninstall` removes NUPM itself: stops the daemon, deletes
# the install + bin dirs, drops launcher copies from fallback PATH dirs,
# removes the bin dir from the persisted PATH, strips the shell-profile
# snippet, and removes the Add/Remove Programs entry.
if ($Uninstall) {
    Write-Host "nupm: uninstalling NUPM..."
    $launcher = Join-Path $binDir "nupm.cmd"
    if (Test-Path -LiteralPath $launcher) {
        try { & $launcher daemon stop *> $null } catch { }
    }
    foreach ($target in @($installDir, $binDir)) {
        if (Test-Path -LiteralPath $target) {
            try {
                Remove-Item -LiteralPath $target -Recurse -Force
                Write-Host "nupm: removed $target"
            } catch {
                Write-Warning "nupm: could not fully remove $target : $($_.Exception.Message)"
            }
        }
    }
    foreach ($fallback in @((Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps"),
                            (Join-Path $HOME ".local\bin"))) {
        foreach ($name in @('nupm', 'novium', 'novium-upm', 'nupm-fast')) {
            foreach ($ext in @('.ps1', '.cmd', '.exe')) {
                $f = Join-Path $fallback "$name$ext"
                if (Test-Path -LiteralPath $f) {
                    Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    $scope = if ($Global) { "Machine" } else { "User" }
    $savedPath = [Environment]::GetEnvironmentVariable("Path", $scope)
    if ($savedPath) {
        $normalizedBin = $binDir.TrimEnd('\', '/')
        $kept = @($savedPath -split ';' | Where-Object {
            $_ -and $_.TrimEnd('\', '/') -ne $normalizedBin
        })
        [Environment]::SetEnvironmentVariable("Path", ($kept -join ';'), $scope)
        Write-Host "nupm: removed $binDir from your $scope PATH."
    }
    foreach ($profile in @((Join-Path $HOME "Documents\WindowsPowerShell\profile.ps1"),
                           (Join-Path $HOME "Documents\PowerShell\Microsoft.PowerShell_profile.ps1"))) {
        if (Test-Path -LiteralPath $profile) {
            $text = Get-Content -LiteralPath $profile -Raw -ErrorAction SilentlyContinue
            if ($text -match '(?s)# >>> nupm shell init >>>.*?# <<< nupm shell init <<<') {
                $text = $text -replace '(?s)\r?\n?# >>> nupm shell init >>>.*?# <<< nupm shell init <<<', ''
                Set-Content -LiteralPath $profile -Value $text -Encoding UTF8 -NoNewline
                Write-Host "nupm: removed shell snippet from $profile"
            }
        }
    }
    foreach ($hive in @("HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\NUPM",
                        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\NUPM")) {
        if (Test-Path $hive) { Remove-Item $hive -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Write-Host "nupm: NUPM removed. Close and reopen your terminal - already-open shells still have the old PATH."
    exit 0
}

# --- Native-command helper ---------------------------------------------------
# In Windows PowerShell 5.1, a native command writing to stderr while
# $ErrorActionPreference = "Stop" becomes a terminating NativeCommandError.
# Relax the preference for the duration of the call and capture stdout only.
function Invoke-Native {
    param([string]$Command, [string[]]$Arguments, [switch]$All)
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
        Output = if ($All) { [string]($output -join "`n") } else { [string]($output | Select-Object -First 1) }
    }
}

# --- Progress with a bar, ETA and self-cycling jokes -----------------------
# A long download must never look frozen: every line carries a percentage, an
# ETA and a different joke, so the user knows it is alive and can keep reading.
$script:InstallJokes = @(
    "It's not stuck, it's thoughtfully paced.",
    "Reticulating splines...",
    "Downloading all of the internet, one package at a time.",
    "Dependency hell called. It wants its circle back.",
    "Have you tried turning it off and on again?",
    "The package is fine. You are the bug.",
    "There is no place like 127.0.0.1.",
    "I would tell you a UDP joke, but you might not get it.",
    "npm install --save-procrastination",
    "It works on my machine. Your machine is clearly jealous.",
    "The compiler is never wrong; it is merely explaining the problem.",
    "Your build is like a fine wine: it needs time.",
    "We tested in production. Thoroughly.",
    "404: Common sense not found.",
    "The resolver considered 10,000 versions and chose chaos.",
    "Your cache has seen things.",
    "This fine package was brought to you by the letter F and the number 404.",
    "I ran it locally and it worked. Then I woke up.",
    "The cache goblin is alphabetizing your download. Again."
)
$script:ProgressTick = 0

function Write-InstallProgress {
    param([string]$Label, [long]$Done, [long]$Total, [double]$Elapsed)
    $joke = $script:InstallJokes[$script:ProgressTick % $script:InstallJokes.Count]
    $script:ProgressTick++
    if ($Total -gt 0) {
        $pct = [int]([Math]::Min(100, $Done * 100.0 / $Total))
        $width = 20
        $filled = [int]($width * $pct / 100)
        $bar = '[' + ('#' * $filled) + ('-' * ($width - $filled)) + ']'
        $rate = if ($Elapsed -gt 0) { $Done / $Elapsed } else { 0 }
        $eta = if ($rate -gt 0) { [int](($Total - $Done) / $rate) } else { 0 }
        $text = ("`r  {0}: {1} {2,3}% ({3}/{4}) ~{5}s left  {6}" -f `
            $Label, $bar, $pct, $Done, $Total, $eta, $joke.PadRight(52).Substring(0, 52))
    } else {
        # No content-length: show bytes + a spinning marker so it never looks frozen.
        $spin = @('|','/','-','\\')[$script:ProgressTick % 4]
        $text = ("`r  {0}: {1} bytes ({2:N1}s elapsed) {3}  {4}" -f `
            $Label, $Done, $Elapsed, $spin, $joke.PadRight(52).Substring(0, 52))
    }
    # Pad to a fixed width so remnants from a previously longer line are cleared.
    $text = $text.PadRight(140).Substring(0, 140)
    [Console]::Error.Write($text)
    [Console]::Error.Flush()
}

function Complete-InstallProgress {
    param([string]$Label, [long]$Done)
    [Console]::Error.Write(("`r  {0}: done ({1} bytes)                                                                       `n" -f $Label, $Done))
    [Console]::Error.Flush()
}

# --- Heartbeat for long operations without byte totals ---------------------
# Extraction, winget install/uninstall and git clone report no bytes, so a
# silent minute looks like a crash. A heartbeat re-prints elapsed time and a
# different joke every interval until Finish-InstallHeartbeat is called.
$script:InstallHeartbeat = $null

function Write-InstallHeartbeat {
    param([string]$Label, [double]$Interval = 2.0)
    if ($script:InstallHeartbeat -ne $null) { return }
    $script:InstallHeartbeat = [Diagnostics.Stopwatch]::StartNew()
    $script:HeartbeatLabel = $Label
    $script:HeartbeatStop = $false
    # [Action] cast is required on Windows PowerShell 5.1 (.NET Framework):
    # bare Task.Run({...}) is ambiguous between Run(Action) and
    # Run(Func<Task>) there and throws, which must never fail an install.
    try {
        $script:HeartbeatJob = [System.Threading.Tasks.Task]::Run([Action]{
            while (-not $script:HeartbeatStop) {
                Start-Sleep -Seconds $script:Interval
                if ($script:HeartbeatStop) { break }
                $elapsed = $script:InstallHeartbeat.Elapsed.TotalSeconds
                $joke = $script:InstallJokes[$script:ProgressTick % $script:InstallJokes.Count]
                $script:ProgressTick++
                $text = ("`r  {0}: {1:N1}s elapsed  {2}" -f $script:HeartbeatLabel, $elapsed, $joke.PadRight(52).Substring(0, 52))
                $text = $text.PadRight(140).Substring(0, 140)
                [Console]::Error.Write($text)
                [Console]::Error.Flush()
            }
        }) | Out-Null
    } catch {
        $script:HeartbeatJob = $null
    }
}

function Finish-InstallHeartbeat {
    if ($script:InstallHeartbeat -eq $null) { return }
    $script:HeartbeatStop = $true
    try { $script:InstallHeartbeat.Stop() } catch { }
    $script:InstallHeartbeat = $null
    [Console]::Error.Write("`r                                                                                                                                                                                                                    `n")
    [Console]::Error.Flush()
}

# --- Cached, streamed HTTP download ----------------------------------------
# HttpClient streams to disk (no buffering) and reports real byte progress.
# A checksum-less copy of every download is kept in the Novium cache so a
# re-run of the installer never fetches the same asset twice.
function Get-DownloadCacheDir {
    $root = Get-EnvDefault "NOVIUM_CACHE_DIR" (Join-Path $env:LOCALAPPDATA "novium\cache")
    $dir = Join-Path $root "downloads"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null

    # Keep the cache bounded: remove entries older than 30 days, then trim
    # oldest-first until it is under 750 MB.
    $cutoff = (Get-Date).AddDays(-30)
    $files = @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue)
    foreach ($file in $files) {
        if ($file.LastWriteTime -lt $cutoff) {
            Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
        }
    }
    $files = @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
               Sort-Object LastWriteTime)
    $total = ($files | Measure-Object Length -Sum).Sum
    while ($total -gt 750MB -and $files.Count -gt 0) {
        $oldest = $files[0]
        $total -= $oldest.Length
        Remove-Item -LiteralPath $oldest.FullName -Force -ErrorAction SilentlyContinue
        $files = @($files | Select-Object -Skip 1)
    }
    return $dir
}

function Get-FileSha256 {
    param([string]$Path)
    try {
        return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    } catch { return "" }
}

# Fetch the release's SHA256SUMS once; an empty table simply disables checking
# (older tags did not publish one). NOVIUM_NO_VERIFY=1 is an explicit opt-out.
function Get-ReleaseHashes {
    param([string]$Tag)
    $hashes = @{}
    if ([string]::IsNullOrWhiteSpace($Tag)) { return $hashes }
    if ((Get-EnvDefault "NOVIUM_NO_VERIFY" "") -in @('1','true','yes','on')) { return $hashes }
    $url = "https://github.com/$repo/releases/download/$Tag/SHA256SUMS"
    $tmp = Join-Path $env:TEMP ("nupm-sums-" + [guid]::NewGuid().ToString("N") + ".txt")
    try {
        if (Download-FileFast -Url $url -OutFile $tmp -Label "checksums") {
            foreach ($line in @(Get-Content -LiteralPath $tmp)) {
                if ($line -match '^\s*([0-9a-fA-F]{64})\s+\S*?([^\s/\\]+)\s*$') {
                    $hashes[$Matches[2]] = $Matches[1].ToLowerInvariant()
                }
            }
        }
    } catch { } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
    return $hashes
}

function Download-FileFast {
    param(
        [string]$Url,
        [string]$OutFile,
        [string]$Label = "download",
        [int]$TimeoutSec = 300,
        [string]$ExpectedSha256 = ""
    )
    $targetDir = Split-Path -Parent $OutFile
    if (-not [string]::IsNullOrEmpty($targetDir)) {
        New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    }
    $cacheKey = [System.BitConverter]::ToString(
        [System.Security.Cryptography.SHA256]::Create().ComputeHash(
            [Text.Encoding]::UTF8.GetBytes($Url))).Replace('-', '').Substring(0, 24)
    $cached = Join-Path (Get-DownloadCacheDir) "$cacheKey.bin"
    # Strip the Mark-of-the-Web from every downloaded file so Defender does
    # not treat a verified NUPM asset as a blocked external file.
    Unblock-File -LiteralPath $cached -ErrorAction SilentlyContinue

    if (Test-Path -LiteralPath $cached) {
        $actual = if ($ExpectedSha256) { Get-FileSha256 -Path $cached } else { "" }
        if (-not $ExpectedSha256 -or $actual -eq $ExpectedSha256.ToLowerInvariant()) {
            Copy-Item -LiteralPath $cached -Destination $OutFile -Force
            Unblock-File -LiteralPath $OutFile -ErrorAction SilentlyContinue
            $size = (Get-Item -LiteralPath $cached).Length
            Write-InstallProgress -Label $Label -Done $size -Total $size -Elapsed 0.001
            Complete-InstallProgress -Label $Label -Done $size
            return $true
        }
        Write-Warning "nupm: cached $Label failed checksum verification; re-downloading."
        Remove-Item -LiteralPath $cached -Force -ErrorAction SilentlyContinue
    }

    $sw = [Diagnostics.Stopwatch]::StartNew()
    $done = 0L
    try {
        Add-Type -AssemblyName System.Net.Http -ErrorAction SilentlyContinue
        $client = New-Object System.Net.Http.HttpClient
        $client.Timeout = [TimeSpan]::FromSeconds($TimeoutSec)
        $response = $client.SendAsync(
            (New-Object System.Net.Http.HttpRequestMessage([Net.Http.HttpMethod]::Get, $Url)),
            [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
        $response.EnsureSuccessStatusCode() | Out-Null
        $total = [long]$response.Content.Headers.ContentLength
        $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        $file = [IO.File]::Create($OutFile)
        try {
            $buffer = New-Object byte[] (1MB)
            $lastPct = -1
            while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                $file.Write($buffer, 0, $read)
                $done += $read
                # Update at least every 50ms, or whenever the percentage tick
                # changes so fast downloads still show visible movement.
                $pctNow = if ($Total -gt 0) { [int]($done * 100.0 / $Total) } else { -1 }
                if ($sw.Elapsed.TotalSeconds -ge 0.05 -or $pctNow -ne $lastPct) {
                    Write-InstallProgress -Label $Label -Done $done -Total $total -Elapsed $sw.Elapsed.TotalSeconds
                    $sw.Restart()
                    $lastPct = $pctNow
                }
            }
        } finally {
            $file.Dispose()
            $stream.Dispose()
            $response.Dispose()
            $client.Dispose()
        }
        if ($ExpectedSha256) {
            $actual = Get-FileSha256 -Path $OutFile
            if ($actual -ne $ExpectedSha256.ToLowerInvariant()) {
                throw "SHA-256 mismatch for $Label (expected $ExpectedSha256, got $actual)"
            }
        }
        Copy-Item -LiteralPath $OutFile -Destination $cached -Force -ErrorAction SilentlyContinue
        Unblock-File -LiteralPath $OutFile -ErrorAction SilentlyContinue
        Write-InstallProgress -Label $Label -Done $done -Total $done -Elapsed 0.2
        Complete-InstallProgress -Label $Label -Done $done
        return $true
    } catch {
        Write-Warning "nupm: streaming download failed ($($_.Exception.Message)); retrying with Invoke-WebRequest."
        $iwr = @{ Uri = $Url; OutFile = $OutFile; TimeoutSec = $TimeoutSec; ErrorAction = 'Stop' }
        if ($PSVersionTable.PSVersion.Major -lt 6) { $iwr['UseBasicParsing'] = $true }
        try {
            Invoke-WebRequest @iwr
            if (Test-Path -LiteralPath $OutFile) {
                if ($ExpectedSha256 -and (Get-FileSha256 -Path $OutFile) -ne $ExpectedSha256.ToLowerInvariant()) {
                    throw "SHA-256 mismatch for $Label after fallback download"
                }
                $size = (Get-Item -LiteralPath $OutFile).Length
                Copy-Item -LiteralPath $OutFile -Destination $cached -Force -ErrorAction SilentlyContinue
                Unblock-File -LiteralPath $OutFile -ErrorAction SilentlyContinue
                Write-InstallProgress -Label $Label -Done $size -Total $size -Elapsed 0.2
                Complete-InstallProgress -Label $Label -Done $size
                return $true
            }
        } catch {
            Write-Warning "nupm: could not download $Url ($($_.Exception.Message))."
        }
        return $false
    }
}

# --- Parallel downloads -------------------------------------------------------
# Downloads multiple files concurrently using runspaces. Each runspace runs an
# independent HttpClient stream, so the overall wall-clock time is set by the
# slowest file rather than the sum of all files. Progress is printed per-file
# from its own runspace; the joke tick is per-runspace so jokes still cycle.
function Download-FilesParallel {
    param(
        [parameter(Mandatory)]
        [hashtable[]]$Items,   # @(@{Url=...; OutFile=...; Label=...; ExpectedSha256=...; TimeoutSec=...}, ...)
        [int]$MaxJobs = 4
    )
    if ($Items.Count -eq 0) { return $true }

    $runspacePool = [RunspaceFactory]::CreateRunspacePool()
    $runspacePool.SetMaxRunspaces($MaxJobs)
    $runspacePool.Open()

    $handles = @()
    foreach ($item in $Items) {
        $ps = [PowerShell]::Create()
        $ps.RunspacePool = $runspacePool
        $ps.AddScript({
            param($Url, $OutFile, $Label, $ExpectedSha256, $TimeoutSec)
            $ErrorActionPreference = 'Continue'
            try {
                Add-Type -AssemblyName System.Net.Http -ErrorAction SilentlyContinue
                $client = New-Object System.Net.Http.HttpClient
                $client.Timeout = [TimeSpan]::FromSeconds($TimeoutSec)
                $response = $client.GetAsync($Url).Result
                $response.EnsureSuccessStatusCode() | Out-Null
                $total = [long]$response.Content.Headers.ContentLength
                $stream = $response.Content.ReadAsStreamAsync().Result
                $targetDir = Split-Path -Parent $OutFile
                if (-not [string]::IsNullOrEmpty($targetDir)) {
                    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
                }
                $file = [IO.File]::Create($OutFile)
                $done = 0L
                $sw = [Diagnostics.Stopwatch]::StartNew()
                $tick = 0
                $buffer = New-Object byte[] (1MB)
                while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $file.Write($buffer, 0, $read)
                    $done += $read
                    $tick++
                    # Print a compact per-line progress from this runspace.
                    if ($sw.Elapsed.TotalSeconds -ge 0.1 -or $tick -eq 1) {
                        $joke = @("It's not stuck...", "Reticulating splines...", "Downloading...",
                                  "Dependency hell called...", "Have you tried turning it off...",
                                  "npm install --save-procrastination", "Your build is like fine wine...",
                                  "404: Common sense not found.")[$tick % 8]
                        $pct = if ($total -gt 0) { [int]($done * 100.0 / $total) } else { 0 }
                        $barW = 16
                        $filled = [int]($barW * $pct / 100)
                        $bar = '[' + ('#' * $filled) + ('-' * ($barW - $filled)) + ']'
                        $rate = if ($sw.Elapsed.TotalSeconds -gt 0) { $done / $sw.Elapsed.TotalSeconds } else { 0 }
                        $eta = if ($rate -gt 0) { [int](($total - $done) / $rate) } else { 0 }
                        $text = ("`r  [{0}] {1} {2,3}% ({3}/{4}) ~{5}s  {6}" -f
                            $Label, $bar, $pct, $done, $total, $eta, $joke.PadRight(44).Substring(0, 44))
                        $text = $text.PadRight(120).Substring(0, 120)
                        [Console]::Error.Write($text)
                        [Console]::Error.Flush()
                        $sw.Restart()
                    }
                }
                $file.Dispose()
                $stream.Dispose()
                $response.Dispose()
                $client.Dispose()
                if ($ExpectedSha256) {
                    $actual = (Get-FileHash -LiteralPath $OutFile -Algorithm SHA256).Hash.ToLowerInvariant()
                    if ($actual -ne $ExpectedSha256.ToLowerInvariant()) {
                        throw "SHA-256 mismatch for $Label"
                    }
                }
                $text = ("`r  [{0}] done ({1} bytes)                                                        `n" -f $Label, $done)
                [Console]::Error.Write($text)
                [Console]::Error.Flush()
                [pscustomobject]@{ Label = $Label; Success = $true }
            } catch {
                [Console]::Error.Write(("`r  [{0}] FAILED: {1}`n" -f $Label, $_.Exception.Message))
                [Console]::Error.Flush()
                [pscustomobject]@{ Label = $Label; Success = $false }
            }
        })
        $ps.AddArgument($item.Url)
        $ps.AddArgument($item.OutFile)
        $ps.AddArgument($item.Label)
        $ps.AddArgument($item.ExpectedSha256)
        $ps.AddArgument($item.TimeoutSec)
        $handle = $ps.BeginInvoke()
        $handles += [pscustomobject]@{ Handle = $handle; PowerShell = $ps; Label = $item.Label }
    }

    $allSuccess = $true
    foreach ($h in $handles) {
        try {
            $results = $h.PowerShell.EndInvoke($h.Handle)
        } catch {
            $allSuccess = $false
        }
        $h.PowerShell.Dispose()
    }

    $runspacePool.Close()
    $runspacePool.Dispose()
    [Console]::Error.Write("`n")
    [Console]::Error.Flush()
    return $allSuccess
}

# --- Fast, safe extraction --------------------------------------------------
# tar.exe ships with Windows 10 and is an order of magnitude faster than
# Python's tarfile for the source bundle. Entries are validated first so a
# hostile archive cannot escape the destination directory.
function Expand-FastArchive {
    param([string]$Archive, [string]$Dest)
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $destRoot = [IO.Path]::GetFullPath($Dest).TrimEnd('\', '/')
    Write-InstallHeartbeat -Label "extracting $([System.IO.Path]::GetFileName($Archive))"

    try {
        if ($Archive -match '\.zip$') {
            Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
            $zip = [System.IO.Compression.ZipFile]::OpenRead($Archive)
            try {
                foreach ($entry in $zip.Entries) {
                    $target = [IO.Path]::GetFullPath([IO.Path]::Combine($Dest, $entry.FullName))
                    if (-not $target.StartsWith($destRoot, [StringComparison]::OrdinalIgnoreCase)) {
                        throw "unsafe archive member: $($entry.FullName)"
                    }
                }
            } finally { $zip.Dispose() }
            [System.IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Dest)
            return $true
        }

        if ($Archive -match '\.tar\.gz$|\.tgz$') {
            $validate = @"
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
"@
            $pyArgs = @()
            if ($script:pyPrefix) { $pyArgs += $script:pyPrefix }
            $pyArgs += @('-c', $validate, $Archive, $Dest)
            $result = Invoke-Native -Command $script:py -Arguments $pyArgs
            if ($result.Code -ne 0) { throw "unsafe or unreadable archive: $Archive" }
            $tar = Get-Command tar.exe -ErrorAction SilentlyContinue
            if ($tar) {
                $tarResult = Invoke-Native -Command $tar.Source -Arguments @('-xzf', $Archive, '-C', $Dest)
                if ($tarResult.Code -eq 0) { return $true }
                Write-Warning "nupm: tar.exe extraction failed; falling back to Python."
            }
        }
    } finally {
        Finish-InstallHeartbeat
    }
    return $false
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
    # `py` is checked first: it lets us pin an exact minor version and avoids
    # stale WindowsApps `python` stubs or older interpreters on PATH.
    @{ Command = 'py';      Prefix = '-3' },
    @{ Command = 'python3'; Prefix = '' },
    @{ Command = 'python';  Prefix = '' }
)

function Find-Python {
    $script:py = $null
    $script:pyPrefix = ""
    Write-Host "nupm: checking for Python 3.10+..."
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Command -ErrorAction SilentlyContinue)) { continue }
        $prefix = $candidate.Prefix

        # The `py` launcher can host several versions. `py -3` picks *some*
        # default (often an old 3.9), so ask for an exact minor version. This
        # also accepts 3.13/3.14+ where only `py` exists and there is no bare
        # `python` command at all.
        if ($candidate.Command -eq 'py') {
            $best = $null
            $bestMinor = -1
            $listing = Invoke-Native -Command 'py' -Arguments @('-0p') -All
            foreach ($line in @($listing.Output -split "`r?`n")) {
                if ($line -match '-V:(\d+)\.(\d+)') {
                    $maj = [int]$Matches[1]
                    $min = [int]$Matches[2]
                    if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 10)) {
                        if ($maj -gt 3 -or $min -gt $bestMinor) {
                            $bestMinor = if ($maj -gt 3) { $min } else { $min }
                            $best = "-$maj.$min"
                        }
                    }
                }
            }
            if ($best) { $prefix = $best }
        }

        $ver = Get-PythonVersion -Command $candidate.Command -Prefix $prefix
        if (-not $ver) { continue }
        $parts = $ver.Trim() -split '\.'
        $major = 0
        $minor = 0
        [void][int]::TryParse($parts[0], [ref]$major)
        if ($parts.Count -gt 1) { [void][int]::TryParse($parts[1], [ref]$minor) }
        if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10)) {
            $script:py = $candidate.Command
            $script:pyPrefix = $prefix
            break
        }
    }

    # Fallback: Python may be installed but not on PATH (no `py` launcher, no
    # bare `python`/`python3`). Check common install locations and the registry.
    if (-not $script:py) {
        $commonPaths = @()
        foreach ($minor in 10..14) {
            $commonPaths += "$env:LOCALAPPDATA\Programs\Python\Python3$minor\python.exe"
            $commonPaths += "C:\Program Files\Python3$minor\python.exe"
        }
        foreach ($path in $commonPaths) {
            if (-not (Test-Path -LiteralPath $path)) { continue }
            $ver = Get-PythonVersion -Command $path -Prefix ""
            if (-not $ver) { continue }
            $parts = $ver.Trim() -split '\.'
            $major = 0; $minor = 0
            [void][int]::TryParse($parts[0], [ref]$major)
            if ($parts.Count -gt 1) { [void][int]::TryParse($parts[1], [ref]$minor) }
            if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10)) {
                $script:py = $path
                $script:pyPrefix = ""
                break
            }
        }
    }
    return ($null -ne $script:py)
}

# --- Detect and (optionally) remove old Python installations ----------------
# Nothing is deleted without explicit approval. Python 3.14/3.15 are kept;
# older system interpreters are offered for removal because they cause the
# "python vs py" confusion NUPM has to work around.
function Get-PythonInstallations {
    $found = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $listing = Invoke-Native -Command 'py' -Arguments @('-0p') -All
        foreach ($line in @($listing.Output -split "`r?`n")) {
            if ($line -match '-V:(\d+)\.(\d+)') {
                $maj = [int]$Matches[1]
                $min = [int]$Matches[2]
                $path = ($line -split '\s+', 3)[-1].Trim()
                $found += [pscustomobject]@{
                    Major = $maj; Minor = $min; Path = $path
                    Source = 'py'; Id = ""
                }
            }
        }
    }
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        foreach ($minor in 8..15) {
            $id = "Python.Python.3.$minor"
            $result = Invoke-Native -Command 'winget' -Arguments @(
                'list', '--id', $id, '--disable-interactivity')
            if ($result.Code -eq 0 -and $result.Output -match [regex]::Escape($id)) {
                $found += [pscustomobject]@{
                    Major = 3; Minor = $minor; Path = 'winget: ' + $id
                    Source = 'winget'; Id = $id
                }
            }
        }
    }
    return @($found | Sort-Object Major, Minor, Path -Unique)
}

function Remove-OldPython {
    if ($KeepOldPython) { return }
    $installs = Get-PythonInstallations
    if (-not $installs -or $installs.Count -eq 0) {
        Write-Host "nupm: no system Python installations detected."
        return
    }
    Write-Host "nupm: detected Python installations:"
    foreach ($item in $installs) {
        Write-Host ("  - Python {0}.{1}  {2}" -f $item.Major, $item.Minor, $item.Path)
    }
    $old = @($installs | Where-Object {
        $_.Major -lt 3 -or ($_.Major -eq 3 -and $_.Minor -lt 14)
    })
    if ($old.Count -eq 0) {
        Write-Host "nupm: all detected Python versions are 3.14+; keeping them."
        return
    }
    # Beta default: NEVER offer to uninstall the user's Pythons during
    # install. NUPM uses its own private Python for itself; older system
    # Pythons are left completely alone unless the user explicitly opted
    # in with -RemoveOldPython (or NOVIUM_REMOVE_OLD_PYTHON=1).
    $removeOld = $RemoveOldPython -or
        ([Environment]::GetEnvironmentVariable("NOVIUM_REMOVE_OLD_PYTHON") -in @('1','true','yes','on'))
    if (-not $removeOld) {
        Write-Host "nupm: older Python(s) found above - leaving them untouched."
        Write-Host "nupm: NUPM runs on its own private Python 3.13.17; your Pythons keep working as-is."
        Write-Host "nupm: (to remove winget-installed old Pythons via this installer, re-run with -RemoveOldPython)"
        return
    }
    $approve = $Yes -or $force
    if (-not $approve -and [Environment]::UserInteractive -and $Host.Name -eq "ConsoleHost") {
        Write-Host ""
        Write-Host "nupm: the above Python versions are older than 3.14 and can cause"
        Write-Host "nupm: 'python' vs 'py' conflicts. NUPM will still install its own"
        Write-Host "nupm: private Python 3.13.17 for running NUPM itself."
        $answer = Read-Host "Uninstall those older system Pythons now? [y/N]"
        $approve = $answer -match '^(y|yes)$'
    }
    if (-not $approve) {
        Write-Host "nupm: kept existing Python installations."
        return
    }
    foreach ($item in $old) {
        if ($item.Source -eq 'winget' -and $item.Id) {
            Write-Host "nupm: uninstalling $($item.Id)..."
            Write-InstallHeartbeat -Label "winget uninstall $($item.Id)"
            try {
                & winget uninstall --id $item.Id --silent --disable-interactivity
            } finally {
                Finish-InstallHeartbeat
            }
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "nupm: winget could not uninstall $($item.Id)."
            }
        } else {
            Write-Warning "nupm: Python $($item.Major).$($item.Minor) at $($item.Path) was not installed by winget; remove it from Settings -> Apps if desired."
        }
    }
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + $env:Path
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
    Write-Host "nupm: installing Python 3.13 (user scope)..."
    Write-InstallHeartbeat -Label "winget install Python.Python.3.13"
    $wingetCode = 1
    try {
        & winget install --id Python.Python.3.13 --scope user --silent `
            --accept-package-agreements --accept-source-agreements
        # Capture immediately: anything in the finally block (or later
        # native calls) may overwrite $LASTEXITCODE before we read it.
        $wingetCode = $LASTEXITCODE
    } finally {
        Finish-InstallHeartbeat
    }
    if ($wingetCode -ne 0) {
        Write-Warning "nupm: winget could not install Python (exit $wingetCode)."
        return $false
    }
    # Refresh PATH from both scopes (a machine-scope Python install lands in
    # the Machine PATH, which this process has not picked up yet), then poll:
    # winget's registration (py launcher entries, PATH) can lag the exit.
    foreach ($attempt in 1..5) {
        $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        $env:Path = (@($machinePath, $userPath, $env:Path) -join ";")
        if (Find-Python) { return $true }
        if ($attempt -lt 5) { Start-Sleep -Seconds 2 }
    }
    return $false
}

Enable-ProfileScripts
[void](Find-Python)
Remove-OldPython
[void](Find-Python)

# --- Provision a private Python runtime with the installer ------------------
# The self-contained EXEs already bundle Python for running NUPM, but a source
# install (and shell profiles) still need a real interpreter. When the machine
# has none, download the official embeddable runtime next to the installation
# and use its absolute path everywhere — no bare `python`, no PATH dependency.
function Install-BundledPython {
    $version = if ($env:NOVIUM_PYTHON_VERSION) { $env:NOVIUM_PYTHON_VERSION } else { "3.13.17" }
    # Match the host architecture: ARM64 Windows needs the arm64 embed zip;
    # an emulated x86 process reports x86 in PROCESSOR_ARCHITECTURE, so the
    # native PROCESSOR_ARCHITEW6432 value wins when present.
    $nativeArch = $env:PROCESSOR_ARCHITEW6432
    if ([string]::IsNullOrWhiteSpace($nativeArch)) { $nativeArch = $env:PROCESSOR_ARCHITECTURE }
    $embedArch = if ($nativeArch -eq "ARM64") { "arm64" } else { "amd64" }
    $url = "https://www.python.org/ftp/python/$version/python-$version-embed-$embedArch.zip"
    $dest = Join-Path $installDir "Python"
    $tmp = Join-Path $env:TEMP ("nupm-python-" + [guid]::NewGuid().ToString("N") + ".zip")
    Write-Host "nupm: downloading private Python $version ..."
    try {
        if (-not (Download-FileFast -Url $url -OutFile $tmp -Label "python-$version")) {
            return $false
        }
        if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
        if (-not (Expand-FastArchive -Archive $tmp -Dest $dest)) {
            Expand-Archive -LiteralPath $tmp -DestinationPath $dest -Force
        }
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

# Resolve which release to install. NOVIUM_RELEASE_TAG pins an exact tag
# (e.g. a beta prerelease, which GitHub's /latest endpoint never returns).
# Otherwise take the newest release overall (the list is newest-first):
# during an all-prerelease train /latest still points at the last stable,
# which would silently install an old version to one-liner users.
function Resolve-NupmTag {
    $pin = Get-EnvDefault "NOVIUM_RELEASE_TAG" ""
    if ($pin) { return $pin }
    try {
        $list = Invoke-RestMethod `
            -Uri "https://api.github.com/repos/$repo/releases?per_page=1" `
            -Headers @{ 'User-Agent' = 'nupm-installer' } `
            -TimeoutSec 15 -ErrorAction Stop
        if ($list -and $list[0].tag_name) { return $list[0].tag_name }
    } catch { }
    try {
        $latest = Invoke-RestMethod `
            -Uri "https://api.github.com/repos/$repo/releases/latest" `
            -Headers @{ 'User-Agent' = 'nupm-installer' } `
            -TimeoutSec 15 -ErrorAction Stop
        return $latest.tag_name
    } catch { return "" }
}

# --- Try to fetch the latest release tarball from GitHub releases -----------
function Fetch-Release {
    Write-Host "nupm: checking for the latest release..."
    $tag = Resolve-NupmTag
    if (-not $tag) {
        Write-Warning "nupm: could not determine the latest release tag; trying git clone instead."
        return $false
    }

    # Prefer the lean source bundle published with the release: it contains
    # only nupm/, bin/, registry/ and the entry scripts (a few MB instead of
    # the ~130 MB full source tarball with build artifacts). Older tags do not
    # have it, so fall back to the tag tarball.
    $releaseHashes = Get-ReleaseHashes -Tag $tag
    $leanSha = if ($releaseHashes.ContainsKey('nupm-source.zip')) { $releaseHashes['nupm-source.zip'] } else { "" }
    # Tag-specific URL: the download cache key is the URL, so "latest" would
    # otherwise keep serving an old bundle forever after a new release.
    $leanUrl = "https://github.com/$repo/releases/download/$tag/nupm-source.zip"
    $tarUrl = "https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
    Write-Host "nupm: downloading release $tag..."
    $tmp = Join-Path $env:TEMP ("nupm-install-" + [guid]::NewGuid().ToString("N"))
    $src = Join-Path $tmp "src"
    try {
        New-Item -ItemType Directory -Force -Path $src | Out-Null

        $archive = Join-Path $tmp "nupm-source.zip"
        $isLean = Download-FileFast -Url $leanUrl -OutFile $archive `
            -Label "nupm-source" -ExpectedSha256 $leanSha
        if ($isLean) {
            if (-not (Expand-FastArchive -Archive $archive -Dest $src)) {
                throw "source bundle extraction failed"
            }
        } else {
            $archive = Join-Path $tmp "nupm.tar.gz"
            if (-not (Download-FileFast -Url $tarUrl -OutFile $archive -Label "source-$tag")) {
                return $false
            }
            if (-not (Expand-FastArchive -Archive $archive -Dest $src)) {
                # Last resort: Python tarfile with the same safety validation.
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
                if ($script:pyPrefix) { $pyArgs += $script:pyPrefix }
                $pyArgs += @('-c', $extractCode, $archive, $src)
                $result = Invoke-Native -Command $script:py -Arguments $pyArgs
                if ($result.Code -ne 0) { throw "tar extraction failed" }
            }
        }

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
        Write-InstallHeartbeat -Label "git clone $repoUrl"
        try {
            $result = Invoke-Native -Command 'git' -Arguments @('clone', '--depth', '1', $repoUrl, $stage)
        } finally {
            Finish-InstallHeartbeat
        }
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
    Write-Host "nupm: if SmartScreen warns, click 'More info' -> 'Run anyway' once."
    Write-Host "nupm: future commands use script shims, so you will not see this again."
    # Pin the URL to the release tag so the download cache cannot serve a
    # stale EXE after NUPM upgrades.
    $frozenTag = Resolve-NupmTag
    $base = if ($frozenTag) { "https://github.com/$repo/releases/download/$frozenTag" } else { "https://github.com/$repo/releases/latest/download" }
    $frozenHashes = Get-ReleaseHashes -Tag $frozenTag
    New-Item -ItemType Directory -Force -Path $installDir | Out-Null

    # Download all self-contained EXEs in parallel.
    $dlItems = @(
        @{ Url = "$base/nupm.exe";       OutFile = Join-Path $installDir 'nupm.exe';       Label = 'nupm.exe';       ExpectedSha256 = if ($frozenHashes.ContainsKey('nupm.exe'))       { $frozenHashes['nupm.exe'] }       else { "" }; TimeoutSec = 120 }
        @{ Url = "$base/novium.exe";     OutFile = Join-Path $installDir 'novium.exe';     Label = 'novium.exe';     ExpectedSha256 = if ($frozenHashes.ContainsKey('novium.exe'))     { $frozenHashes['novium.exe'] }     else { "" }; TimeoutSec = 120 }
        @{ Url = "$base/nupm-fast.exe";  OutFile = Join-Path $installDir 'nupm-fast.exe';  Label = 'nupm-fast.exe';  ExpectedSha256 = if ($frozenHashes.ContainsKey('nupm-fast.exe')) { $frozenHashes['nupm-fast.exe'] } else { "" }; TimeoutSec = 60  }
    )
    if (-not (Download-FilesParallel -Items $dlItems -MaxJobs 3)) {
        Write-Warning "nupm: one or more parallel downloads failed; falling back to one-at-a-time."
        foreach ($name in @('nupm.exe', 'novium.exe')) {
            $target = Join-Path $installDir $name
            $expected = if ($frozenHashes.ContainsKey($name)) { $frozenHashes[$name] } else { "" }
            if (-not (Download-FileFast -Url "$base/$name" -OutFile $target `
                        -Label $name -TimeoutSec 120 -ExpectedSha256 $expected)) {
                Write-Warning "nupm: could not download $name."
                return $false
            }
            Unblock-File -LiteralPath $target -ErrorAction SilentlyContinue
        }
        $fast = Join-Path $installDir 'nupm-fast.exe'
        $fastSha = if ($frozenHashes.ContainsKey('nupm-fast.exe')) { $frozenHashes['nupm-fast.exe'] } else { "" }
        if (Download-FileFast -Url "$base/nupm-fast.exe" -OutFile $fast `
                -Label "nupm-fast" -TimeoutSec 60 -ExpectedSha256 $fastSha) {
            Unblock-File -LiteralPath $fast -ErrorAction SilentlyContinue
        } else {
            Write-Warning "nupm: native fast client unavailable; using Python fallback."
        }
    } else {
        # Remove Mark-of-the-Web so Defender SmartScreen doesn't block on every launch.
        foreach ($name in @('nupm.exe', 'novium.exe', 'nupm-fast.exe')) {
            $target = Join-Path $installDir $name
            if (Test-Path -LiteralPath $target) {
                Unblock-File -LiteralPath $target -ErrorAction SilentlyContinue
            }
        }
        $fast = Join-Path $installDir 'nupm-fast.exe'
        if (-not (Test-Path -LiteralPath $fast)) {
            Write-Warning "nupm: native fast client unavailable; using Python fallback."
        }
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
        $fastPs = ""
        if (Test-Path -LiteralPath (Join-Path $binDir "nupm-fast.exe")) {
            $fastPrefix = @"
if not exist "%~dp0nupm-fast.exe" goto python
"%~dp0nupm-fast.exe" %*
if errorlevel 3 goto python
exit /b !ERRORLEVEL!
:python
"@
            $fastPs = @"
`$fast = Join-Path `$PSScriptRoot 'nupm-fast.exe'
if (Test-Path -LiteralPath `$fast) {
  & `$fast @args
  if (`$LASTEXITCODE -ne 3) { exit `$LASTEXITCODE }
}
"@
        }
        $psShim = @"
$fastPs& "$ExePath" @args
exit `$LASTEXITCODE
"@
        $cmdShim = @"
@echo off
setlocal EnableDelayedExpansion
$fastPrefix"$ExePath" %*
exit /b %ERRORLEVEL%
"@
    } else {
        # Embed an absolute interpreter path and the exact `py -3.X` selector:
        # a bare `python` fails on PCs where only the launcher exists, and
        # `py -3` can silently pick a different (older) interpreter.
        # `$py` may be a full path (from common-location fallback) or a bare
        # command name; resolve either to an absolute .exe path.
        if ([IO.File]::Exists($py)) {
            $pyExe = $py
        } else {
            $pyExe = (Get-Command $py).Source
        }
        $prefix = "-S"
        if ($pyPrefix) { $prefix = "$pyPrefix -S" }
        $fastCmd = ""
        $fastPs = ""
        if (Test-Path -LiteralPath (Join-Path $binDir "nupm-fast.exe")) {
            $fastCmd = @"
if not exist "%~dp0nupm-fast.exe" goto python
"%~dp0nupm-fast.exe" %*
if errorlevel 3 goto python
exit /b !ERRORLEVEL!
:python
"@
            $fastPs = @"
`$fast = Join-Path `$PSScriptRoot 'nupm-fast.exe'
if (Test-Path -LiteralPath `$fast) {
  & `$fast @args
  if (`$LASTEXITCODE -ne 3) { exit `$LASTEXITCODE }
}
"@
        }
        $psShim = @"
$fastPs& "$pyExe" $prefix `"$EntryPath`" @args
exit `$LASTEXITCODE
"@
        $cmdShim = @"
@echo off
setlocal EnableDelayedExpansion
$fastCmd"$pyExe" $prefix "$EntryPath" %*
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
    Write-InstallHeartbeat -Label "registering PowerShell profile" -Interval 1.0
    try {
        foreach ($name in @('powershell', 'pwsh')) {
            & $launcher shell init $name --install *> $null
        }
    } finally {
        Finish-InstallHeartbeat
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
        # `nupm setup` returns nonzero for a failed optional install; don't let
        # Windows PowerShell 5.1 turn stderr chatter or exit codes into a
        # terminating "crash". The setup output above stays streamed live.
        $oldPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $launcher setup --yes --no-register
        } finally {
            $ErrorActionPreference = $oldPreference
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "nupm: setup finished with exit code $LASTEXITCODE; run 'nupm doctor' to see what needs attention."
        }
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
        # Last resort on a Python-having machine: the self-contained
        # release EXEs need neither an interpreter nor git.
        if (Fetch-Frozen) {
            $script:UseFrozen = $true
        } else {
            throw "nupm: error: could not download or clone NUPM."
        }
    }
}
Create-Shim
Add-ToPath -Dir $binDir
Ensure-CommandVisible
Register-PowerShell

# Initialize a project manifest so the install is immediately usable.
Write-Host "nupm: initializing project manifest (novium.json)..."
Write-InstallHeartbeat -Label "initializing project manifest" -Interval 1.0
try {
    & (Join-Path $binDir "nupm.cmd") init --force *> $null
} finally {
    Finish-InstallHeartbeat
}
if ($LASTEXITCODE -ne 0) {
    Write-Warning "nupm: init finished with exit code $LASTEXITCODE; run 'nupm init' manually."
} else {
    Write-Host "nupm: manifest initialized."
}

# Smoke-test the launchers before declaring success.
Write-Host "nupm: smoke-testing launchers..."
foreach ($name in @('nupm', 'novium')) {
    $launcher = Join-Path $binDir "$name.cmd"
    & $launcher --version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "nupm: error: $name launcher failed its smoke test."
    }
}
Write-Host "nupm: launchers verified."

# One approval at the end finishes the whole machine setup.
Complete-Setup

Write-Host ""
Write-Host "nupm: starting background daemon (keeps later commands instant)..."
Write-InstallHeartbeat -Label "daemon start" -Interval 1.0
try {
    & (Join-Path $binDir "nupm.cmd") daemon start *> $null
} finally {
    Finish-InstallHeartbeat
}

# Auto-verify in front of the user: version banner + first-run check.
$versionLine = & (Join-Path $binDir "nupm.cmd") --version 2>$null
if ($versionLine) { Write-Host "nupm: verified $versionLine" }
try {
    $quick = & (Join-Path $binDir "nupm.cmd") quickstart 2>$null
    if ($LASTEXITCODE -eq 0 -and $quick) {
        Write-Host "nupm: quickstart:"
        $quick | Select-Object -First 4 | ForEach-Object { Write-Host "  $_" }
    }
} catch { }

Write-Host "nupm: installed successfully."
Write-Host "  Launchers: $binDir\nupm.ps1, $binDir\nupm.cmd, $binDir\novium.ps1, $binDir\novium.cmd"
Write-Host "             $binDir\novium-upm.ps1, $binDir\novium-upm.cmd"
$sessionEntries = @($env:PATH -split ';' | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') })
if ($sessionEntries -contains $binDir.TrimEnd('\')) {
    Write-Host "  nupm is ready to run right now - no terminal restart needed (other open terminals get launchers from the already-on-PATH copy; new terminals get it from PATH)."
} else {
    Write-Host "  Close and reopen your terminal (already-open terminals won't see the new PATH), then run these essentials:"
}
Write-Host "    nupm --version              # verify NUPM (instant via native fast client)"
Write-Host "    nupm doctor                 # check tools, PATH and shell integration"
Write-Host "    nupm i python 3.13.2        # install a pinned tool"
Write-Host "    nupm setup --dry-run        # preview missing dependencies"
Write-Host "    nupm benchmark              # measure command latency on this PC"
Write-Host "    nupm help all               # every command"
Write-Host ""

# A double-clicked installer closes its console immediately on exit; hold it
# open so the messages above can actually be read. Automation passes -NoPause.
# The wait is bounded (60 s): a terminal-launched installer must never sit
# at this prompt indefinitely looking hung.
if (-not $NoPause -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
    try {
        $deadline = (Get-Date).AddSeconds(60)
        $lastShown = -1
        while ((Get-Date) -lt $deadline) {
            $remaining = [int][Math]::Ceiling(($deadline - (Get-Date)).TotalSeconds)
            if ($remaining -ne $lastShown) {
                $lastShown = $remaining
                $line = "nupm: installation complete. Press Enter to close this window (auto-closes in ${remaining}s)... "
                Write-Host "`r$($line.PadRight(110))" -NoNewline
            }
            if ([Console]::KeyAvailable) {
                $key = [Console]::ReadKey($true)
                if ($key.Key -eq 'Enter') { break }
            }
            Start-Sleep -Milliseconds 100
        }
        Write-Host ""
    } catch { }
}
