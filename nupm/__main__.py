"""Allow running nupm as a module: python -m nupm [command] ..."""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
