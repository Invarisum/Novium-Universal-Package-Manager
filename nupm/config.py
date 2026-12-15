"""Global configuration for NUPM.

Loaded (in priority order, later overrides earlier):
  1. Built-in defaults
  2. ``~/.config/nupm/nupm.conf`` (XDG) or ``~/.novium/nupm.conf`` (legacy)
  3. ``./nupm.conf`` (project-local)
  4. ``NOVIUM_CONFIG`` env var (explicit path, highest priority)

All values can be overridden by CLI flags and environment variables.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

try:  # Python >= 3.11
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[import-not-found,import-untyped]


DEFAULTS: dict[str, Any] = {
    "registry": "",
    "jobs": 8,
    "graceful": False,
    "cache_dir": "",
    "offline": False,
    "require_signature": False,
    "publisher_key": "",
}


def _candidate_paths() -> list[Path]:
    """Ordered list of config file locations to check (lowest to highest priority)."""
    home = Path.home()
    candidates = [
        home / ".config" / "nupm" / "nupm.conf",
        home / ".novium" / "nupm.conf",
        Path.cwd() / "nupm.conf",
    ]
    env_cfg = os.environ.get("NOVIUM_CONFIG", "")
    if env_cfg:
        candidates.append(Path(env_cfg))
    return candidates


def load_config() -> dict[str, Any]:
    """Merge built-in defaults with the first existing config file found.

    Returns a plain dict. Missing files are silently skipped.
    Parse errors are warned about (to stderr) so a broken nupm.conf is
    visible instead of silently falling back to defaults.
    """
    cfg = dict(DEFAULTS)
    for path in _candidate_paths():
        if not path.is_file():
            continue
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except Exception as exc:
            print(f"nupm: warning: could not parse config file {path}: {exc}",
                  file=sys.stderr)
            continue
        if isinstance(data, dict):  # pragma: no branch
            cfg.update(data)
    return cfg


def config_value(cfg: dict[str, Any], key: str, env_var: str,
                 cli_value: Any = None, default: Any = None) -> Any:
    """Resolve a config value: CLI flag > env var > config file > default."""
    if cli_value is not None:
        return cli_value
    env = os.environ.get(env_var, "")
    if env:
        return env
    if key in cfg:
        return cfg[key]
    return default


def config_bool(cfg: dict[str, Any], key: str, env_var: str,
                cli_value: bool | None = None,
                default: bool = False) -> bool:
    """Resolve a boolean config value (accepts 1/true/yes/0/false/no)."""
    raw = config_value(cfg, key, env_var, cli_value, default)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def config_int(cfg: dict[str, Any], key: str, env_var: str,
               cli_value: int | None = None,
               default: int = 0) -> int:
    """Resolve an integer config value."""
    raw = config_value(cfg, key, env_var, cli_value, default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def config_str(cfg: dict[str, Any], key: str, env_var: str,
               cli_value: str | None = None,
               default: str = "") -> str:
    """Resolve a string config value."""
    raw = config_value(cfg, key, env_var, cli_value, default)
    return str(raw) if raw is not None else default
