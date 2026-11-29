#!/usr/bin/env python3
"""Build ``dist/nupm-source.zip``: the lean payload downloaded by install.ps1.

A full GitHub source tarball contains CI artifacts (``build/`` ~100 MiB,
``dist/`` ~30 MiB, caches and tests).  Decompressing that on a fresh PC is the
slowest part of installing NUPM.  This bundle contains only what a source
install actually needs, so the download and extraction stay small and fast.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "nupm-source.zip"

INCLUDE_FILES = (
    "novium.py",
    "novium-upm.py",
    "nupm.py",
    "pyproject.toml",
    "novium.json",
    "README.md",
    "LICENSE",
)
INCLUDE_TREES = ("nupm", "bin", "registry", "docs", "cpp", "scripts")
EXCLUDE_PARTS = {
    "__pycache__", ".git", ".github", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".hypothesis", ".novium", "build", "dist", ".cache",
    "docs-ghost", "tests", "examples",
}


def iter_files() -> list[Path]:
    files = [ROOT / name for name in INCLUDE_FILES if (ROOT / name).is_file()]
    for tree in INCLUDE_TREES:
        base = ROOT / tree
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if EXCLUDE_PARTS.intersection(path.relative_to(ROOT).parts):
                continue
            # Build scripts are useful for contributors only.
            if tree == "scripts" and path.name.startswith("build_"):
                continue
            files.append(path)
    # De-duplicate while preserving order.
    return list(dict.fromkeys(files))


def main(argv: list[str] | None = None) -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    files = iter_files()
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6) as zf:
        for path in files:
            zf.write(path, path.relative_to(ROOT).as_posix())
    label = OUT.relative_to(ROOT) if OUT.is_relative_to(ROOT) else OUT
    print(f"built {label}: {len(files)} files, "
          f"{OUT.stat().st_size / (1024 * 1024):.1f} MiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
