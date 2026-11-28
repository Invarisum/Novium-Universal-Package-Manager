# Per-user WiX Toolset installer (no admin, no .NET SDK required).
# Downloads the official WiX NuGet package and extracts the CLI tools.
param(
    [string]$Version = "6.0.2",
    [string]$InstallDir = "$env:LOCALAPPDATA\Novium\wix"
)

$ErrorActionPreference = "Stop"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

$url = "https://api.nuget.org/v3-flatcontainer/wix/$Version/wix.$Version.nupkg"
$tmp = Join-Path $env:TEMP "wix-$Version.nupkg"
$zip = Join-Path $env:TEMP "wix-$Version.zip"
$stage = Join-Path $env:TEMP "wix-$Version-extract"

Write-Host "nupm: downloading WiX $Version ..."
$downloaded = $false
foreach ($attempt in 1..3) {
    try {
        Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing -TimeoutSec 300 -ErrorAction Stop
        if ((Test-Path $tmp) -and ((Get-Item $tmp).Length -gt 0)) { $downloaded = $true }
    } catch {
        if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
            & curl.exe -fL --max-time 300 -o $tmp $url 2>$null
            if ((Test-Path $tmp) -and ((Get-Item $tmp).Length -gt 0)) { $downloaded = $true }
        }
    }
    if ($downloaded) { break }
    Start-Sleep -Seconds (5 * $attempt)
}
if (-not $downloaded) { throw "nupm: could not download WiX $Version from $url" }
Copy-Item $tmp $zip -Force
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
Expand-Archive -Path $zip -DestinationPath $stage -Force

$tools = Join-Path $stage "tools\net6.0\any"
if (-not (Test-Path (Join-Path $tools "wix.exe"))) {
    throw "WiX tools not found in package"
}

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item (Join-Path $tools "*") $InstallDir -Recurse -Force

# Wrapper: allow the net6.0 tool to run on newer installed runtimes.
$wrapper = Join-Path $InstallDir "wix.cmd"
@"
@echo off
set DOTNET_ROLL_FORWARD=Major
"$(Join-Path $InstallDir 'wix.exe')" %*
"@ | Set-Content -Path $wrapper -Encoding ASCII

$env:DOTNET_ROLL_FORWARD = "Major"
& (Join-Path $InstallDir "wix.exe") --version

# Persist on the user PATH (idempotent).
try {
    $key = "HKCU:\Environment"
    $path = (Get-ItemProperty -Path $key -Name Path).Path
    $entries = @($path -split ';' | Where-Object { $_ })
    if (-not ($entries | Where-Object { $_.TrimEnd('\') -ieq $InstallDir.TrimEnd('\') })) {
        Set-ItemProperty -Path $key -Name Path -Value (($entries + $InstallDir) -join ';')
        Write-Host "nupm: added $InstallDir to your user PATH"
    }
} catch {
    Write-Warning "nupm: could not persist PATH; use $wrapper directly"
}

Write-Host "nupm: WiX installed at $InstallDir"
