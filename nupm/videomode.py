"""Director's-cut mode for filming demos (not for production use).

A tiny state file, ``<NOVIUM_HOME>/video-mode.json``, lets an external
"studio" console (scripts/studio.ps1) direct what NUPM shows on camera:

- ``enabled``: master switch for every override below.
- ``joke_index``: the exact joke (or typo-needle) that fires next, instead of
  a random pick — so the demo can land the intended punchline on take.
- ``version``: the version string ``nupm --version`` displays (e.g. pinning
  "1.4.0" while a beta build is installed, so the video shows the stable
  number).

The file is read lazily on each command and never affects behavior when
absent or disabled — production installs simply don't have it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_STATE_FILE = "video-mode.json"


def _state_path() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    base = Path(root).expanduser() if root else Path.home() / ".novium"
    return base / _STATE_FILE


def read_state() -> dict[str, Any]:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def enabled() -> bool:
    """Master switch: True only when the studio wrote ``enabled: true``."""
    return bool(read_state().get("enabled"))


def update(**fields: Any) -> dict[str, Any]:
    """Merge ``fields`` into the state file and return the new state."""
    state = read_state() if _state_path().is_file() else {}
    state.update(fields)
    write_state(state)
    return state


def clear() -> dict[str, Any]:
    """Disable video mode and drop all overrides."""
    state = {"enabled": False}
    write_state(state)
    return state


def joke_index(count: int) -> int | None:
    """Deterministic joke index when the director queued one, else None.

    Out-of-range or non-integer values fall back to random (None).
    """
    if not enabled():
        return None
    raw = read_state().get("joke_index")
    try:
        index = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return index if 0 <= index < count else None


def version_override() -> str | None:
    """Version string the studio wants on camera, when enabled."""
    if not enabled():
        return None
    value = read_state().get("version")
    return str(value) if value else None
