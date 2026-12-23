#!/usr/bin/env python3
"""Build a Chocolatey package (``nupm.<version>.nupkg``) for NUPM.

Chocolatey is Windows' native package manager; this script emits a standard
``nupm.nuspec`` plus ``chocolateyInstall.ps1`` / ``chocolateyUninstall.ps1``
that download the released ``nupm-setup.exe`` and run it silently, so users
on Windows can simply run ``choco install nupm`` against a directory (or a
hosted feed) containing the generated ``.nupkg``.

Everything except the optional ``choco pack`` step is standard library, so
this runs on any build host. When ``choco`` is unavailable the packaging
files are still written and a clear message is printed (mirrors the
``build_deb`` behavior for ``dpkg-deb``).

Usage:
    python scripts/build_chocolatey_package.py \
        [--version X] [--repo-url URL] [--setup-exe PATH] \
        [--setup-sha256 HEX] [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "dist" / "choco"

_VERSION_RE = re.compile(
    r"""(?m)^[ \t]*version[ \t]*=[ \t]*["']([^"']+)["']""")

_NUSPEC_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd">
  <metadata>
    <id>nupm</id>
    <version>__VERSION__</version>
    <title>NUPM (Novium Universal Package Manager)</title>
    <authors>Invarisum</authors>
    <owners>Invarisum</owners>
    <projectUrl>__REPO_URL__</projectUrl>
    <iconUrl>__REPO_URL__/raw/main/docs/assets/logo-nupm.png</iconUrl>
    <licenseUrl>__REPO_URL__/blob/main/LICENSE</licenseUrl>
    <projectSourceUrl>__REPO_URL__</projectSourceUrl>
    <packageSourceUrl>__REPO_URL__</packageSourceUrl>
    <docsUrl>__REPO_URL__/blob/main/README.md</docsUrl>
    <bugTrackerUrl>__REPO_URL__/issues</bugTrackerUrl>
    <requireLicenseAcceptance>false</requireLicenseAcceptance>
    <description>
NUPM turns a fresh Windows PC into a ready-to-code development machine: one
content-addressed cache for packages, runtimes, models and tools, installed
with SHA-256-verified downloads and a deterministic lockfile.
    </description>
    <summary>Universal package manager for the Novium stack (Windows).</summary>
    <releaseNotes>__REPO_URL__/releases/tag/v__VERSION__</releaseNotes>
    <tags>nupm novium package-manager devtools winget</tags>
    <copyright>Copyright Invarisum</copyright>
  </metadata>
  <files>
    <file src="tools\\**" target="tools" />
  </files>
</package>
"""

_INSTALL_TEMPLATE = """# NUPM Chocolatey installer: download the released nupm-setup.exe and run
# it silently. PATH registration is handled by the setup program itself.
$ErrorActionPreference = 'Stop'
$packageArgs = @{
  packageName   = $env:ChocolateyPackageName
  url           = '__SETUP_URL__'
  checksum      = '__SETUP_SHA256__'
  checksumType  = 'sha256'
  fileType      = 'exe'
  silentArgs    = '--quiet'
  validExitCodes = @(0)
}
Install-ChocolateyPackage @packageArgs
"""

_UNINSTALL_TEMPLATE = """# NUPM Chocolatey uninstaller: run the setup program's own uninstaller so
# install dirs, PATH entries and profile snippets are removed cleanly.
$ErrorActionPreference = 'Stop'
$setup = Join-Path $env:ChocolateyPackageFolder 'tools\\nupm-setup.exe'
if (-not (Test-Path -LiteralPath $setup)) {
  # Fall back to the installed copy the setup program registered.
  $installed = Join-Path $env:LOCALAPPDATA 'Novium\\NUPM\\nupm-setup.exe'
  if (Test-Path -LiteralPath $installed) { $setup = $installed }
}
if (Test-Path -LiteralPath $setup) {
  $packageArgs = @{
    packageName   = $env:ChocolateyPackageName
    fileType      = 'exe'
    file          = $setup
    silentArgs    = '--uninstall --quiet'
    validExitCodes = @(0)
  }
  Uninstall-ChocolateyPackage @packageArgs
} else {
  Write-Host 'nupm-setup.exe not found; nothing to uninstall.'
}
"""


def read_version(root: Path = ROOT) -> str:
    text = (Path(root) / "pyproject.toml").read_text(encoding="utf-8")
    match = _VERSION_RE.search(text)
    if not match:
        raise ValueError("could not read project version from pyproject.toml")
    return re.sub(r"\+l(\d+)$", r"-l\1", match.group(1))


def repo_url() -> str:
    """Resolve the project URL (NOVIUM_REPO_URL env or pyproject [project.urls])."""
    explicit = __import__("os").environ.get("NOVIUM_REPO_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    try:
        text = (Path(ROOT) / "pyproject.toml").read_text(encoding="utf-8")
        section = text.split("[project.urls]", 1)[-1].split("\n[", 1)[0]
        match = re.search(r'(?m)^\s*(?:Homepage|Repository)\s*=\s*"([^"]+)"',
                          section)
        if match:
            return match.group(1).rstrip("/")
    except OSError:
        pass
    return "https://github.com/Invarisum/Novium-Universal-Package-Manager"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def nuspec_version(version: str) -> str:
    """Map the Python version to a Chocolatey/SemVer-compatible string.

    Python pre-releases like ``1.4.0b3``/``1.4.0rc1``/``1.4.0dev0`` must carry
    a hyphen in SemVer 2 (``1.4.0-b3``) for ``choco pack`` to accept them.
    """
    version = re.sub(r"\+l(\d+)$", r"-l\1", version)
    return re.sub(r"""^(\d+\.\d+\.\d+)((?:a|b|rc|dev)\S*)$""",
                  r"\1-\2", version)


def build(out: Path, version: str, repo: str, setup_url: str,
          setup_sha256: str) -> Path:
    """Write the package tree and pack it when choco is available.

    Returns the ``.nupkg`` path when packed, else the ``nuspec`` path.
    """
    out = Path(out)
    version = nuspec_version(version)
    pkg_dir = out / "nupm"
    tools = pkg_dir / "tools"
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    tools.mkdir(parents=True, exist_ok=True)

    nuspec = (_NUSPEC_TEMPLATE
              .replace("__VERSION__", version)
              .replace("__REPO_URL__", repo))
    (pkg_dir / "nupm.nuspec").write_text(nuspec, encoding="utf-8")

    install_ps = (_INSTALL_TEMPLATE
                  .replace("__SETUP_URL__", setup_url)
                  .replace("__SETUP_SHA256__", setup_sha256))
    # PowerShell scripts must be ASCII-safe for choco pack; use CRLF endings.
    (tools / "chocolateyInstall.ps1").write_bytes(
        install_ps.replace("\n", "\r\n").encode("ascii"))
    (tools / "chocolateyUninstall.ps1").write_bytes(
        _UNINSTALL_TEMPLATE.replace("\n", "\r\n").encode("ascii"))

    choco = shutil.which("choco")
    if not choco:
        print("choco not found: wrote packaging files only "
              "(pack on a Windows host or in CI with Chocolatey installed).",
              flush=True)
        return pkg_dir / "nupm.nuspec"

    nupkg = out / f"nupm.{version}.nupkg"
    command = [choco, "pack", str(pkg_dir / "nupm.nuspec"), "--out", str(out)]
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip(), flush=True)
    if result.returncode != 0:
        if result.stderr.strip():
            print(result.stderr.strip(), file=sys.stderr)
        raise SystemExit(f"choco pack failed with exit code {result.returncode}")
    if not nupkg.is_file():
        raise SystemExit("choco pack reported success but produced no .nupkg")
    return nupkg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=None,
                        help="release version (default: pyproject)")
    parser.add_argument("--repo-url", default="",
                        help="project URL (default: discovered)")
    parser.add_argument("--setup-exe", default="",
                        metavar="PATH",
                        help="path to a built nupm-setup.exe; its SHA-256 is "
                             "computed when --setup-sha256 is not given")
    parser.add_argument("--setup-sha256", default="", metavar="HEX",
                        help="SHA-256 of the released nupm-setup.exe "
                             "(overrides --setup-exe hashing)")
    parser.add_argument("--out", default=str(DEFAULT_OUT),
                        help="output directory (default: dist/choco)")
    args = parser.parse_args(argv)

    try:
        version = args.version or read_version()
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    repo = args.repo_url or repo_url()
    tag_version = version
    setup_name = "nupm-setup.exe"
    setup_url = f"{repo}/releases/download/v{tag_version}/{setup_name}"
    setup_sha256 = args.setup_sha256
    if not setup_sha256 and args.setup_exe:
        setup_path = Path(args.setup_exe)
        if not setup_path.is_file():
            print(f"error: setup exe not found: {setup_path}", file=sys.stderr)
            raise SystemExit(2)
        setup_sha256 = sha256_of(setup_path)
    if not setup_sha256:
        print("warning: no --setup-sha256/--setup-exe given; the generated "
              "chocolateyInstall.ps1 has an empty checksum and must be "
              "filled before publishing.", file=sys.stderr)

    result = build(Path(args.out), version, repo, setup_url, setup_sha256)
    print(f"Chocolatey package artifact: {result}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
