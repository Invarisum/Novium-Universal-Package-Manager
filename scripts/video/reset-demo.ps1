# Reset the demo project + history + daemon so the next take is identical.
# Called by scripts/studio.ps1 'reset', or directly between takes.

param(
    [string]$Project = 'C:\nupm-demo',
    [string]$Repo = 'C:\Users\uchih\Novium software stack\Novium Universal Package Manager'
)

$ErrorActionPreference = 'SilentlyContinue'

# 1. Stop the daemon (it may hold handles in the demo dir)
& py "$Repo\novium-upm.py" daemon stop *>$null

# 2. Kill any straggler process whose CWD is inside the demo dir
$demo = $Project
Get-Process python -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        $p = $_.Path
        if ($p -and (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)").CommandLine -match [regex]::Escape($demo)) {
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    } catch { }
}

# 3. Wipe the demo project and recreate the pristine pre-state
Remove-Item -LiteralPath $demo -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $demo | Out-Null
# Write BOM-free UTF-8 (PowerShell 5.1 `Set-Content -Encoding UTF8` adds a BOM).
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$manifestJson = @'
{
  "name": "demo",
  "version": "1.0.0",
  "edition": "2024",
  "kind": "lang"
}
'@
[IO.File]::WriteAllText((Join-Path $demo 'novium.json'), $manifestJson + "`n", $utf8NoBom)

# 4. Wipe the file history store (fresh `nupm log` for the take)
$noviumHome = Join-Path $env:USERPROFILE '.novium'
Remove-Item -LiteralPath (Join-Path $noviumHome 'history') -Recurse -Force -ErrorAction SilentlyContinue

# 5. Reset video-mode to on, no queued joke, stable version on camera
& py -c "import sys; sys.path.insert(0, r'$Repo'); from nupm import videomode; videomode.update(enabled=True, joke_index=None, version='1.4.0')"

Write-Host "reset complete: $demo is pristine, history cleared, video mode on (version 1.4.0)"
