#!/usr/bin/env python3
"""Build Windows EXE artifacts for NUPM with PyInstaller.

Produces in ``dist/windows/``:
  * ``nupm.exe``       — standalone full CLI
  * ``novium.exe``     — standalone pure runner/builder
  * ``nupm-setup.exe`` — self-installing setup (bundles both + NUPM payload)

Requires: pip install pyinstaller (and a Windows host for .exe output).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "windows"
WORK = ROOT / "build" / "windows-pyinstaller"
SPECS = ROOT / "build" / "windows-specs"
ICON = ROOT / "docs" / "assets" / "logo-nupm.ico"
_USE_CACHE = False


def _project_version() -> str:
    """Display version from pyproject (``1.4+l2`` -> ``1.4-l2``)."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not match:
        return ""
    return re.sub(r"\+l(\d+)$", r"-l\1", match.group(1))


def _version_tuple() -> tuple[int, int, int, int]:
    """Numeric FILEVERSION quad from pyproject (``1.4.0b3`` -> ``(1, 4, 0, 3)``)."""
    version = _project_version()
    nums = [int(n) for n in re.findall(r"\d+", version)] if version else []
    nums = ([*nums, 0, 0, 0, 0])[:4]
    return (nums[0], nums[1], nums[2], nums[3])


# PyInstaller's --version-file format is Python syntax (eval'd by
# PyInstaller.utils.win32.versioninfo), NOT raw RC syntax: an RC-style file
# fails with "Failed to deserialize VSVersionInfo" (verified live in the
# v1.4-b3 release build, 2026-12-15).
_VERSION_TEMPLATE = """\
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={quad},
    prodvers={quad},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [StringTable('040904B0',
        [StringStruct('CompanyName', 'Novium'),
         StringStruct('FileDescription', 'Novium Universal Package Manager'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', '{internal}'),
         StringStruct('LegalCopyright', 'Copyright © Invarisum-Novium systems division'),
         StringStruct('OriginalFilename', '{filename}'),
         StringStruct('ProductName', 'Novium Universal Package Manager'),
         StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [0x409, 1200])])
  ]
)
"""


def _write_version_file(name: str) -> Path:
    """Write a per-executable VERSIONINFO resource (``--version-file``).

    A nameless EXE (no VERSIONINFO) looks far more suspicious to SmartScreen
    than an identified one; WINDOWS.md requires this resource on every
    shipped binary but the build never actually passed one.
    """
    quad_nums = _version_tuple()
    quad = "(" + ", ".join(str(n) for n in quad_nums) + ")"
    version = _project_version() or ".".join(str(n) for n in quad_nums)
    WORK.mkdir(parents=True, exist_ok=True)
    path = WORK / f"version-{name}.rc"
    path.write_text(
        _VERSION_TEMPLATE.format(quad=quad, version=version,
                                 internal=name, filename=f"{name}.exe"),
        encoding="utf-8")
    return path


def _clean() -> None:
    # Keep PyInstaller's work/spec directories when caching so repeated builds
    # reuse the analysis cache instead of re-parsing every module.
    targets = (DIST,) if _USE_CACHE else (DIST, WORK, SPECS)
    for path in targets:
        if path.exists():
            shutil.rmtree(path)
    DIST.mkdir(parents=True, exist_ok=True)


def _pyinstaller(*args: str) -> None:
    command = [sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm",
               "--distpath", str(DIST), "--workpath", str(WORK),
               "--specpath", str(SPECS), "--paths", str(ROOT), *args]
    if not _USE_CACHE:
        command.insert(3, "--clean")
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main(argv: list[str] | None = None) -> int:
    global _USE_CACHE
    args = list(argv if argv is not None else sys.argv[1:])
    _USE_CACHE = ("--cache" in args or os.environ.get("NOVIUM_BUILD_CACHE", "")
                  .strip().lower() in ("1", "true", "yes", "on"))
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
    # Bundle pyproject.toml at the archive root so frozen builds report the
    # shipped version via _source_version() instead of falling back to
    # whatever (possibly stale) dist metadata the build environment has.
    icon_args = ["--icon", str(ICON)] if ICON.is_file() else []
    common = ["--collect-submodules", "nupm", "--collect-data", "nupm",
              "--copy-metadata", "novium-upm",
              "--add-data", f"{ROOT / 'pyproject.toml'};.", *icon_args]

    _pyinstaller(*common, "--version-file", str(_write_version_file("nupm")),
                 "--name", "nupm", "novium-upm.py")
    _pyinstaller(*common, "--version-file", str(_write_version_file("novium")),
                 "--name", "novium", "novium.py")

    # The native fast client is part of the installer package, not an option.
    # Python stays as the fallback for commands the helper doesn't handle.
    # When this file is run directly, sys.path[0] is the scripts/ directory,
    # so add the repo root to make `scripts` importable as a namespace package.
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts import build_accelerator

    if build_accelerator.main([]) != 0:
        print("Build warning: native fast helper could not be built.", file=sys.stderr)
    fast_exe = DIST / "nupm-fast.exe"
    if not fast_exe.is_file():
        print("Build warning: nupm-fast.exe missing; Python fallback will be used.",
              file=sys.stderr)

    # Stage a clean payload copy: a worked-in tree carries __pycache__
    # (~5 MiB) that fresh CI checkouts don't, which would bloat setup.exe
    # and make local builds differ from published ones.
    stage_pkg = WORK / "payload-stage" / "nupm"
    if stage_pkg.parent.exists():
        shutil.rmtree(stage_pkg.parent)
    shutil.copytree(
        ROOT / "nupm", stage_pkg,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )

    payload = [
        "--add-data", f"{stage_pkg};payload/nupm",
        "--add-data", f"{ROOT / 'novium.py'};payload",
        "--add-data", f"{ROOT / 'novium-upm.py'};payload",
        "--add-data", f"{ROOT / 'pyproject.toml'};payload",
        "--add-data", f"{DIST / 'nupm.exe'};bin",
        "--add-data", f"{DIST / 'novium.exe'};bin",
    ]
    if fast_exe.is_file():
        payload += ["--add-data", f"{fast_exe};bin"]
    # Optional fully-offline Python: point NOVIUM_PYTHON_DIR at an extracted
    # embeddable runtime and it is embedded in the setup EXE. Without it, the
    # installer provisions Python at run time (embedded payload, system Python
    # or an approved download) — the installer still works on a blank PC.
    python_dir = os.environ.get("NOVIUM_PYTHON_DIR", "").strip()
    if python_dir and Path(python_dir).is_dir():
        payload += ["--add-data", f"{python_dir};payload/python"]
        print(f"Embedding Python runtime from {python_dir}", flush=True)
    _pyinstaller(*payload, *icon_args,
                 "--version-file", str(_write_version_file("nupm-setup")),
                 "--name", "nupm-setup", "scripts/windows_installer.py")

    print("\nBuilt:")
    for exe in sorted(DIST.glob("*.exe")):
        print(f"  {exe} ({exe.stat().st_size / (1024 * 1024):.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
