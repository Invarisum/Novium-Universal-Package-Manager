#!/usr/bin/env python3
"""Main standalone entrypoint for Novium Universal Package Manager."""

import sys
from pathlib import Path

# Ensure nupm is in Python path
sys.path.insert(0, str(Path(__file__).parent.resolve()))

# --- Ultra-fast --version path ------------------------------------------------
# Reads pyproject.toml directly (~0.1 ms) instead of importing nupm.cli
# (~300 ms with all its dependencies). This keeps `nupm --version` instant.
if "--version" in sys.argv or "-V" in sys.argv:
    root = Path(__file__).resolve().parent
    version = "1.4-l2"
    try:
        with open(root / "pyproject.toml", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("version") and "=" in line:
                    version = line.split("=", 1)[1].strip().strip("\"'")
                    # PEP 440 local transport form (1.4+l2) -> display form (1.4-l2).
                    channel = version.partition("+l")
                    if channel[1] and channel[2].isdigit():
                        version = f"{channel[0]}-l{channel[2]}"
                    break
    except OSError:
        pass
    # Director's video mode (nupm/videomode.py): the studio can pin the
    # version string shown on camera. Read the tiny JSON directly so this
    # path stays import-free and instant; never affects normal installs.
    try:
        import json
        import os

        home = os.environ.get("NOVIUM_HOME", "").strip()
        base = Path(home).expanduser() if home else Path.home() / ".novium"
        state = json.loads((base / "video-mode.json").read_text(encoding="utf-8"))
        if state.get("enabled") and state.get("version"):
            version = str(state["version"])
    except (OSError, ValueError, TypeError):
        pass
    print(f"nupm {version}")
    sys.exit(0)

from nupm.cli import main

if __name__ == "__main__":
    sys.exit(main())
