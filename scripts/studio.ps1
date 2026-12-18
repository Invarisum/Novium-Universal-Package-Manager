# NUPM Studio — the director's console for filming demos.
# Run this in a SECOND terminal tab. The camera only sees the FIRST tab.
#
#   nupm-studio> help
#
# Everything here works live while the camera rolls: queue the exact joke
# that fires next, tamper the lockfile on cue, flip the displayed version,
# reset the demo project between takes, pause/resume GitHub CI.

$ErrorActionPreference = 'Stop'
$DemoProject = 'C:\nupm-demo'
$Repo = 'C:\Users\uchih\Novium software stack\Novium Universal Package Manager'
$StatePath = Join-Path $env:USERPROFILE '.novium\video-mode.json'

function Invoke-NupmPy([string]$code, [string[]]$rest = @()) {
    # Runs a snippet against the repo's nupm package with the same
    # NOVIUM_HOME the camera tab reads.
    & py -c "import sys; sys.path.insert(0, r'$Repo'); $code" @rest
}

function Show-Status {
    if (Test-Path $StatePath) {
        Write-Host ("state: " + (Get-Content $StatePath -Raw).Trim()) -ForegroundColor DarkGray
    } else {
        Write-Host 'video mode: never configured' -ForegroundColor DarkGray
    }
    if (Test-Path (Join-Path $DemoProject 'novium.lock.json')) {
        Write-Host "demo project: $DemoProject (lockfile present)" -ForegroundColor DarkGray
    } else {
        Write-Host "demo project: $DemoProject (no lockfile)" -ForegroundColor DarkGray
    }
}

function Invoke-CorruptLock {
    $lock = Join-Path $DemoProject 'novium.lock.json'
    if (-not (Test-Path $lock)) {
        Write-Host "no lockfile at $lock -- run 'nupm i' in the demo project first" -ForegroundColor Red
        return
    }
    $raw = [IO.File]::ReadAllText($lock)
    $m = [regex]::Match($raw, '("contentHash"\s*:\s*")([0-9a-fA-F])')
    if (-not $m.Success) {
        Write-Host 'could not find contentHash in the lockfile' -ForegroundColor Red
        return
    }
    $flip = if ($m.Groups[2].Value -ne '0') { '0' } else { '1' }
    $tampered = $raw.Substring(0, $m.Groups[2].Index) + $flip + $raw.Substring($m.Groups[2].Index + 1)
    [IO.File]::WriteAllText($lock, $tampered)
    Write-Host 'contentHash tampered (valid JSON) -- `nupm lock verify` now prints code 1-04' -ForegroundColor Yellow
}

function Invoke-HealLock {
    Push-Location $DemoProject
    try {
        & py (Join-Path $Repo 'novium-upm.py') i | Out-Null
    } finally {
        Pop-Location
    }
    Write-Host 'ran `nupm i` -- lockfile recomputed' -ForegroundColor Green
}

function Invoke-CiPause {
    foreach ($wf in 'ci.yml','ci-linux.yml','ci-macos.yml','coverage-combined.yml') {
        gh workflow disable $wf --repo Invarisum/Novium-Universal-Package-Manager 2>$null
    }
    Write-Host 'GitHub CI paused (all 4 workflows disabled)' -ForegroundColor Yellow
}

function Invoke-CiResume {
    foreach ($wf in 'ci.yml','ci-linux.yml','ci-macos.yml','coverage-combined.yml') {
        gh workflow enable $wf --repo Invarisum/Novium-Universal-Package-Manager 2>$null
    }
    Write-Host 'GitHub CI resumed (all 4 workflows enabled)' -ForegroundColor Green
}

Write-Host ''
Write-Host 'NUPM STUDIO -- director''s console' -ForegroundColor Cyan
Write-Host 'camera tab = first terminal. this tab = everything else.' -ForegroundColor DarkGray
Write-Host ''
Show-Status
Write-Host ''

while ($true) {
    $line = Read-Host 'nupm-studio'
    if (-not $line) { continue }
    $parts = $line.Trim() -split '\s+', 2
    $cmd = $parts[0].ToLowerInvariant()
    $arg = if ($parts.Count -gt 1) { $parts[1].Trim() } else { '' }

    switch ($cmd) {
        'help' {
            Write-Host @'
  mode on | off       enable/disable video mode (joke + version overrides)
  joke <n|text|off>   queue the exact joke that fires next (index, text, off=random)
  version <x|off>     override the version `nupm --version` shows on camera
  corrupt lock        tamper contentHash -> `nupm lock verify` prints code 1-04
  heal lock           run `nupm i` to recompute the lockfile
  reset               reset demo project + history + daemon (clean take)
  ci pause | resume   disable/enable GitHub workflows around filming
  status              show current state
  exit
'@
        }
        'mode' {
            if ($arg -eq 'off') {
                Invoke-NupmPy 'from nupm import videomode; videomode.clear()' | Out-Null
                Write-Host 'video mode OFF' -ForegroundColor DarkGray
            } else {
                Invoke-NupmPy 'from nupm import videomode; videomode.update(enabled=True)' | Out-Null
                Write-Host 'video mode ON' -ForegroundColor Green
            }
        }
        'joke' {
            if (-not $arg) { Write-Host 'usage: joke <n|text|off>' -ForegroundColor DarkGray }
            else { & py (Join-Path $Repo 'scripts\video\queue-joke.py') $arg }
        }
        'version' {
            if ($arg -eq 'off' -or -not $arg) {
                Invoke-NupmPy 'from nupm import videomode; videomode.update(enabled=True, version=None)' | Out-Null
                Write-Host 'version override off (shows repo version)' -ForegroundColor DarkGray
            } else {
                Invoke-NupmPy 'import sys; from nupm import videomode; videomode.update(enabled=True, version=sys.argv[1])' @($arg) | Out-Null
                Write-Host "version override -> $arg" -ForegroundColor Green
            }
        }
        'corrupt' {
            if ($arg -eq 'lock') { Invoke-CorruptLock } else { Write-Host 'usage: corrupt lock' -ForegroundColor DarkGray }
        }
        'heal' {
            if ($arg -eq 'lock') { Invoke-HealLock } else { Write-Host 'usage: heal lock' -ForegroundColor DarkGray }
        }
        'reset' {
            & (Join-Path $Repo 'scripts\video\reset-demo.ps1') -Project $DemoProject
        }
        'ci' {
            if ($arg -eq 'pause') { Invoke-CiPause }
            elseif ($arg -eq 'resume') { Invoke-CiResume }
            else { Write-Host 'usage: ci pause | resume' -ForegroundColor DarkGray }
        }
        'status' { Show-Status }
        'exit' { break }
        default { Write-Host "unknown: $cmd (try 'help')" -ForegroundColor DarkGray }
    }
    if ($cmd -eq 'exit') { break }
}
