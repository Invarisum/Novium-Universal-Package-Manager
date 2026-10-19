<#
.SYNOPSIS
    Mirror the project's documentation into the docs-only "ghost" repository.

.DESCRIPTION
    Copies the verbatim documentation set (root *.md + LICENSE + docs/*.md) into
    docs-ghost/, which is its own git repository (pinned byte-exact via
    `* -text`). INDEX.md, .gitignore and .gitattributes in the mirror are left
    untouched. Use -Commit to also stage + commit the refresh.

.EXAMPLE
    pwsh scripts/sync-docs.ps1
    pwsh scripts/sync-docs.ps1 -Commit -Message "docs: refresh mirror"
#>
[CmdletBinding()]
param(
    [switch]$Commit,
    [string]$Message = "docs: sync documentation mirror"
)

$ErrorActionPreference = "Stop"

$root  = Split-Path -Parent $PSScriptRoot
$ghost = Join-Path $root "docs-ghost"
$docs  = Join-Path $root "docs"

if (-not (Test-Path $docs)) { throw "No docs/ directory at $root" }
if (-not (Test-Path $ghost)) { New-Item -ItemType Directory -Path $ghost | Out-Null }
New-Item -ItemType Directory -Path (Join-Path $ghost "docs") -Force | Out-Null

$rootFiles = @("README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md",
               "STRESS_REPORT.md", "LICENSE")
foreach ($f in $rootFiles) {
    $src = Join-Path $root $f
    if (Test-Path $src) { Copy-Item $src (Join-Path $ghost $f) -Force }
}
Copy-Item (Join-Path $docs "*.md") (Join-Path $ghost "docs") -Force

$count = $rootFiles.Count + (Get-ChildItem $docs -Filter *.md).Count
Write-Host "Mirrored $count document(s) -> $ghost"

if ($Commit) {
    git -C $ghost add -A
    if (git -C $ghost diff --cached --quiet) {
        Write-Host "No documentation changes to commit."
    } else {
        git -C $ghost commit -m $Message | Out-Null
        git -C $ghost log --oneline -1
    }
}
