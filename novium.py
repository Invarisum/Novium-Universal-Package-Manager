#!/usr/bin/env python3
"""Standalone entrypoint for the `novium` runner/builder CLI.

The full family CLI is available as `nupm novium ...`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))

from nupm.runner import main

if __name__ == "__main__":
    sys.exit(main())
