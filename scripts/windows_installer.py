#!/usr/bin/env python3
"""Self-installing Windows executable for NUPM.

Built with PyInstaller by ``scripts/build_windows_installer.py``. When frozen,
the NUPM payload and the ``nupm.exe`` / ``novium.exe`` binaries are bundled as
data and copied into per-user locations. Safe to re-run: PATH entries are only
added once.

Usage (when built as an exe)::

    nupm-setup.exe [--dir DIR] [--no-path] [--quiet] [--uninstall]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "Novium"
PKG_DIR = "NUPM"
BIN_DIR = "bin"


def bundle_root() -> Path:
    """Directory holding bundled payload files (PyInstaller or source mode)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def local_appdata() -> Path:
    value = os.environ.get("LOCALAPPDATA")
    if value:
        return Path(value)
    return Path.home() / "AppData" / "Local"


def default_install_dir() -> Path:
    override = os.environ.get("NOVIUM_INSTALL_DIR", "").strip()
    return Path(override) if override else local_appdata() / APP_NAME / PKG_DIR


def default_bin_dir() -> Path:
    override = os.environ.get("NOVIUM_BIN_DIR", "").strip()
    return Path(override) if override else local_appdata() / APP_NAME / BIN_DIR


def _path_entries() -> list[str]:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return [p for p in str(value).split(";") if p.strip()]
    except Exception:
        return list(os.environ.get("PATH", "").split(os.pathsep))


def add_to_path(directory: Path) -> bool:
    """Persist directory in the user PATH; return True when it was added."""
    target = str(directory)
    existing = _path_entries()
    if any(p.rstrip("\\/").lower() == target.rstrip("\\/").lower() for p in existing):
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                              ";".join([*existing, target]))
        return True
    except Exception:
        return False


def remove_from_path(directory: Path) -> None:
    target = str(directory).rstrip("\\/").lower()
    remaining = [p for p in _path_entries() if p.rstrip("\\/").lower() != target]
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                              ";".join(remaining))
    except Exception:
        pass


def install(install_dir: Path, bin_dir: Path, manage_path: bool, quiet: bool) -> int:
    root = bundle_root()
    payload = root / "payload"
    if not payload.is_dir():
        print("nupm setup: bundled payload is missing", file=sys.stderr)
        return 1

    install_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(payload, install_dir, dirs_exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)

    for name in ("nupm", "novium"):
        source = root / "bin" / f"{name}.exe"
        if source.is_file():
            shutil.copy2(source, bin_dir / f"{name}.exe")
        # .cmd fallback works even when the EXE is blocked by policy.
        (bin_dir / f"{name}.cmd").write_text(
            "@echo off\r\n"
            f'"{install_dir / ("novium-upm.py" if name == "nupm" else "novium.py")}" %*\r\n',
            encoding="utf-8")

    if manage_path:
        if add_to_path(bin_dir):
            print(f"nupm setup: added {bin_dir} to your user PATH")
        else:
            print("nupm setup: PATH already configured")

    launcher = bin_dir / "nupm.exe"
    if launcher.is_file():
        try:
            result = subprocess.run([str(launcher), "--version"],
                                    capture_output=True, text=True, timeout=30)
            if result.returncode != 0:
                print("nupm setup: smoke test failed", file=sys.stderr)
                return 1
            if not quiet:
                print(f"nupm setup: {result.stdout.strip()}")
        except Exception as exc:
            print(f"nupm setup: smoke test failed: {exc}", file=sys.stderr)
            return 1

    if not quiet:
        print(f"nupm setup: installed to {install_dir}")
        print("Open a new terminal, then run: nupm --version ; novium --version")
    return 0


def uninstall(install_dir: Path, bin_dir: Path, quiet: bool) -> int:
    remove_from_path(bin_dir)
    for directory in (bin_dir, install_dir):
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
    if not quiet:
        print("nupm setup: uninstalled")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install NUPM on Windows")
    parser.add_argument("--dir", default="", help="Installation directory")
    parser.add_argument("--bin-dir", default="", help="Launcher directory")
    parser.add_argument("--no-path", action="store_true", help="Do not modify PATH")
    parser.add_argument("--uninstall", action="store_true", help="Remove NUPM")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    install_dir = Path(args.dir).resolve() if args.dir else default_install_dir()
    bin_dir = Path(args.bin_dir).resolve() if args.bin_dir else default_bin_dir()
    if args.uninstall:
        return uninstall(install_dir, bin_dir, args.quiet)
    return install(install_dir, bin_dir, not args.no_path, args.quiet)


if __name__ == "__main__":
    raise SystemExit(main())
