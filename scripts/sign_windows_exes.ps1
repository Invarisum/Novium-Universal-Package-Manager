#!/usr/bin/env pwsh
# Optional Authenticode signing for the release EXEs.
#
# SmartScreen reputation is only granted to files signed with an EV code
# signing certificate (and after Microsoft has seen enough signed downloads).
# With a standard OV certificate this removes the "unknown publisher" warning
# but may not immediately remove the SmartScreen warning.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PfxBase64,
    [Parameter(Mandatory = $true)][string]$Password,
    [string[]]$Files = @(),
    [string]$TimestampUrl = "http://timestamp.digicert.com"
)
$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($PfxBase64) -or [string]::IsNullOrWhiteSpace($Password)) {
    Write-Host "sign: no certificate supplied; skipping"
    exit 0
}

# Locate signtool.exe from the installed Windows SDK.
$signtool = $null
$kits = ${env:ProgramFiles(x86)}
if ($kits) {
    $sdk = Join-Path $kits "Windows Kits\10\bin"
    if (Test-Path -LiteralPath $sdk) {
        $candidate = Get-ChildItem -LiteralPath $sdk -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\' } |
            Sort-Object FullName -Descending | Select-Object -First 1
        if ($candidate) { $signtool = $candidate.FullName }
    }
}
if (-not $signtool -or -not (Test-Path -LiteralPath $signtool)) {
    throw "sign: signtool.exe not found; install the Windows SDK"
}

$pfx = Join-Path $env:TEMP ("nupm-signing-" + [guid]::NewGuid().ToString("N") + ".pfx")
try {
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($PfxBase64))
    foreach ($file in $Files) {
        if (-not (Test-Path -LiteralPath $file)) { continue }
        Write-Host "sign: $file"
        & $signtool sign /f $pfx /p $Password /fd sha256 `
            /tr $TimestampUrl /td sha256 $file
        if ($LASTEXITCODE -ne 0) { throw "sign: failed for $file (exit $LASTEXITCODE)" }
    }
} finally {
    Remove-Item -LiteralPath $pfx -Force -ErrorAction SilentlyContinue
}
exit 0
