# Register N self-hosted GitHub Actions runner instances on this machine.
#
# A single runner instance processes only one job at a time. Registering
# several instances with the SAME labels lets GitHub distribute jobs across
# them, so build-windows, build-unix and release can run in parallel.
#
# Requires an administrator PowerShell and a runner registration token from
# Settings -> Actions -> Runners -> New self-hosted runner.
#
# Examples:
#   .\scripts\setup_multiple_runners.ps1 -Count 4 -Repo OWNER/REPO -Token ABC...
#   .\scripts\setup_multiple_runners.ps1 -Uninstall -Count 4
[CmdletBinding()]
param(
    [int]$Count = 4,
    [string]$Repo = "",
    [string]$Token = "",
    [string]$Version = "2.328.0",
    [string]$Root = "$env:LOCALAPPDATA\Novium\runners",
    [string]$NamePrefix = "novium-runner",
    [string]$Labels = "self-hosted",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

function Test-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal(
        [Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-RunnerPackage {
    $zip = Join-Path $env:TEMP "actions-runner-win-x64-$Version.zip"
    if (-not (Test-Path -LiteralPath $zip)) {
        $url = "https://github.com/actions/runner/releases/download/v$Version/actions-runner-win-x64-$Version.zip"
        Write-Host "runner: downloading $url"
        $iwr = @{ Uri = $url; OutFile = $zip; TimeoutSec = 600; ErrorAction = 'Stop' }
        if ($PSVersionTable.PSVersion.Major -lt 6) { $iwr['UseBasicParsing'] = $true }
        Invoke-WebRequest @iwr
    }
    return $zip
}

if (-not (Test-Admin)) {
    throw "runner: run this script from an elevated (Administrator) PowerShell."
}

$rootPath = [IO.Path]::GetFullPath($Root)
New-Item -ItemType Directory -Force -Path $rootPath | Out-Null
$zipPath = $null

foreach ($index in 1..$Count) {
    $name = "$NamePrefix-$index"
    $dir = Join-Path $rootPath $name
    $work = Join-Path $rootPath "_work-$index"

    if ($Uninstall) {
        if (Test-Path -LiteralPath (Join-Path $dir "svc.cmd")) {
            Push-Location $dir
            try { & .\svc.cmd stop; & .\svc.cmd uninstall } catch { Write-Warning $_ }
            Pop-Location
        }
        Write-Host "runner: unregistered $name"
        continue
    }

    if (-not $zipPath) { $zipPath = Get-RunnerPackage }
    if (-not (Test-Path -LiteralPath (Join-Path $dir "Runner.Listener.dll"))) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Expand-Archive -LiteralPath $zipPath -DestinationPath $dir -Force
    }

    if (-not (Test-Path -LiteralPath (Join-Path $dir ".credentials"))) {
        Push-Location $dir
        try {
            & .\config.cmd --url "https://github.com/$Repo" --token $Token `
                --name $name --labels $Labels --work $work --unattended --replace
        } finally {
            Pop-Location
        }
    }

    Push-Location $dir
    try {
        & .\svc.cmd install --startuptype auto
        & .\svc.cmd start
    } finally {
        Pop-Location
    }
    Write-Host "runner: installed and started $name (labels: $Labels)"
}

if (-not $Uninstall) {
    Write-Host ""
    Write-Host "runner: $Count instances registered with '$Labels'."
    Write-Host "runner: GitHub will distribute jobs across all of them."
}
