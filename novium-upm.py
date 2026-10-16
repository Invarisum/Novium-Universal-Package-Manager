#!/usr/bin/env python3
"""Main standalone entrypoint for Novium Universal Package Manager."""

import sys
from pathlib import Path

# Ensure nupm is in Python path
sys.path.insert(0, str(Path(__file__).parent.resolve()))

from nupm.cli import main

if __name__ == "__main__":
    sys.exit(main())
