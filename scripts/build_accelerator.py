#!/usr/bin/env python3
"""Build the optional native fast-path helper (`nupm-fast`).

Handles `--version` and mistyped commands before Python starts. If no C++
compiler is available, the build is skipped and NUPM works exactly as before.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "cpp" / "fastcli.cpp"


def project_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    body = text.split("[project]", 1)[-1].split("\n[", 1)[0]
    for line in body.splitlines():
        if line.strip().startswith("version"):
            return line.split("=", 1)[1].strip().strip('"\'')
    return "1.4.0"


def compiler() -> list[str] | None:
    override = os.environ.get("NOVIUM_CXX", "").strip()
    if override:
        return [override]
    for name in ("g++", "clang++", "cl"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def main(argv: list[str] | None = None) -> int:
    command = compiler()
    if not SOURCE.is_file():
        print("accelerator: source missing; skipping", file=sys.stderr)
        return 0
    if command is None:
        print("accelerator: no C++ compiler found; skipping (optional)")
        return 0
    output = ROOT / "dist" / "windows" / ("nupm-fast.exe" if sys.platform == "win32"
                                          else "nupm-fast")
    output.parent.mkdir(parents=True, exist_ok=True)
    define = f"NUPM_VERSION=\"{project_version()}\""
    if command[0].endswith("cl") or command[0].lower().endswith("cl.exe"):
        args = [*command, f"/D{define}", f"/Fe:{output}", str(SOURCE)]
    else:
        args = [*command, "-O2", "-std=c++11", f"-D{define}", "-o", str(output),
                str(SOURCE)]
        if sys.platform == "win32":
            args.append("-lws2_32")
    print("+", " ".join(args), flush=True)
    subprocess.run(args, cwd=ROOT, check=True)
    print(f"accelerator: built {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
