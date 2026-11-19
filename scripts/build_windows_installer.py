#!/usr/bin/env python3
"""Build Windows EXE artifacts for NUPM with PyInstaller.

Produces in ``dist/windows/``:
  * ``nupm.exe``       — standalone full CLI
  * ``novium.exe``     — standalone pure runner/builder
  * ``nupm-setup.exe`` — self-installing setup (bundles both + NUPM payload)

Requires: pip install pyinstaller (and a Windows host for .exe output).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "windows"
WORK = ROOT / "build" / "windows-pyinstaller"
SPECS = ROOT / "build" / "windows-specs"


def _clean() -> None:
    for path in (DIST, WORK, SPECS):
        if path.exists():
            shutil.rmtree(path)
    DIST.mkdir(parents=True, exist_ok=True)


def _pyinstaller(*args: str) -> None:
    command = [sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm",
               "--clean", "--distpath", str(DIST), "--workpath", str(WORK),
               "--specpath", str(SPECS), "--paths", str(ROOT), *args]
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> int:
    if sys.platform != "win32":
        print("Windows EXE builds require a Windows host (use CI).", file=sys.stderr)
        return 2
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("Install PyInstaller first: python -m pip install pyinstaller",
              file=sys.stderr)
        return 2

    _clean()
    common = ["--collect-submodules", "nupm", "--collect-data", "nupm",
              "--copy-metadata", "novium-upm"]

    _pyinstaller(*common, "--name", "nupm", "novium-upm.py")
    _pyinstaller(*common, "--name", "novium", "novium.py")

    payload = [
        "--add-data", f"{ROOT / 'nupm'};payload/nupm",
        "--add-data", f"{ROOT / 'novium.py'};payload",
        "--add-data", f"{ROOT / 'novium-upm.py'};payload",
        "--add-data", f"{ROOT / 'pyproject.toml'};payload",
        "--add-data", f"{DIST / 'nupm.exe'};bin",
        "--add-data", f"{DIST / 'novium.exe'};bin",
    ]
    _pyinstaller(*payload, "--name", "nupm-setup", "scripts/windows_installer.py")

    print("\nBuilt:")
    for exe in sorted(DIST.glob("*.exe")):
        print(f"  {exe} ({exe.stat().st_size / (1024 * 1024):.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
