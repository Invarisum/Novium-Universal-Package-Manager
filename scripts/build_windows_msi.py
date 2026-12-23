#!/usr/bin/env python3
"""Build a per-user MSI installer for NUPM using WiX Toolset 6.

Requires ``python scripts/install_wix.ps1`` first (per-user, no admin/SDK).
Produces ``dist/windows/nupm-<version>.msi``.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

try:  # Python >= 3.11
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[import-not-found,import-untyped]

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "windows"
BUILD = ROOT / "build" / "msi"
UPGRADE_CODE = "4A8D1F2E-6B7C-4D9E-8F3A-0B1C2D3E4F50"


def project_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    raw = re.sub(r"\+l(\d+)$", r"-l\1", str(data["project"]["version"]))
    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", raw)
    if not match:
        return "1.0.0"
    major, minor, patch = match.groups()
    return f"{major}.{minor}.{patch or 0}"


def wix_exe() -> Path:
    override = os.environ.get("NOVIUM_WIX", "").strip()
    if override:
        return Path(override)
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Novium" / "wix" / "wix.exe"
    if local.is_file():
        return local
    from shutil import which

    found = which("wix")
    return Path(found) if found else local


def wix_version(version: str) -> str:
    """Convert a PEP 440 version to WiX's numeric major.minor.build.revision.

    WiX rejects prerelease suffixes such as ``1.4.0rc2``; the package filename
    still keeps the full version, only the MSI Product Version is normalized.
    """
    import re

    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", version.strip())
    if not match:
        raise ValueError(f"cannot derive a WiX version from {version!r}")
    major, minor, patch = match.groups()
    return f"{major}.{minor}.{patch or '0'}.0"


def write_wxs(version: str, exe_dir: Path) -> Path:
    BUILD.mkdir(parents=True, exist_ok=True)
    nupm = exe_dir / "nupm.exe"
    novium = exe_dir / "novium.exe"
    for exe in (nupm, novium):
        if not exe.is_file():
            raise FileNotFoundError(f"missing EXE: {exe} (run build_windows_installer.py first)")
    source = f"""<Wix xmlns="http://wixtoolset.org/schemas/v4/wxs">
  <Package Name="Novium Universal Package Manager"
           Version="{wix_version(version)}"
           Manufacturer="Invarisum-Novium systems division"
           UpgradeCode="{{{UPGRADE_CODE}}}"
           Scope="perUser"
           Compressed="yes">
    <MajorUpgrade DowngradeErrorMessage="A newer version of NUPM is already installed." />
    <MediaTemplate EmbedCab="yes" />

    <StandardDirectory Id="LocalAppDataFolder">
      <Directory Id="INSTALLFOLDER" Name="Novium">
        <Directory Id="BIN" Name="bin">
          <Component Id="NupmExe" Guid="*">
            <File Id="nupm.exe" Source="{nupm}" KeyPath="yes" />
          </Component>
          <Component Id="NoviumExe" Guid="*">
            <File Id="novium.exe" Source="{novium}" KeyPath="yes" />
          </Component>
          <Component Id="PathEntry" Guid="*">
            <Environment Id="NupmPath" Name="PATH" Value="[BIN]" Part="last"
                         Action="set" System="no" Permanent="no" />
            <RegistryValue Root="HKCU" Key="Software\\Novium\\NUPM"
                           Name="installed" Type="integer" Value="1" KeyPath="yes" />
          </Component>
        </Directory>
      </Directory>
    </StandardDirectory>

    <Feature Id="Main" Title="NUPM" Level="1">
      <ComponentRef Id="NupmExe" />
      <ComponentRef Id="NoviumExe" />
      <ComponentRef Id="PathEntry" />
    </Feature>
  </Package>
</Wix>
"""
    path = BUILD / "NUPM.wxs"
    path.write_text(source, encoding="utf-8")
    return path


def main() -> int:
    if sys.platform != "win32":
        print("MSI builds require Windows (use CI).", file=sys.stderr)
        return 2
    version = project_version()
    exe = wix_exe()
    if not exe.is_file():
        print("WiX not found. Run: powershell -File scripts/install_wix.ps1",
              file=sys.stderr)
        return 2
    DIST.mkdir(parents=True, exist_ok=True)
    wxs = write_wxs(version, DIST)
    out = DIST / f"nupm-{version}.msi"
    env = dict(os.environ, DOTNET_ROLL_FORWARD="Major")
    command = [str(exe), "build", "-o", str(out), str(wxs)]
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, env=env, check=True)
    print(f"Built {out} ({out.stat().st_size / (1024 * 1024):.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
