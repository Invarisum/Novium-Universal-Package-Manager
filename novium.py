#!/usr/bin/env python3
"""Standalone entrypoint for the `novium` family CLI."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))

from nupm.family import main

if __name__ == "__main__":
    sys.exit(main())
