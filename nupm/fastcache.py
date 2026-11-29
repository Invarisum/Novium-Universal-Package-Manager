"""Tiny, dependency-free JSON cache for expensive metadata lookups.

Only immutable-ish data belongs here (registry indexes, tool version probes).
Entries are keyed by a caller-supplied string, kept under the shared Novium
cache root and guarded by a TTL.  Corrupt or stale entries are ignored rather
than raising, so a cache problem can never break a package operation.
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")


def cache_root() -> Path:
    """Same root as :func:`nupm.cache.PackageCache.default_cache_root`."""
    override = (os.environ.get("NOVIUM_CACHE_DIR")
                or os.environ.get("NOVIUM_PKG_CACHE") or "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "novium" / "pkg"
    return Path.home() / ".novium" / "pkg"


def _path_for(key: str) -> Path:
    import hashlib

    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return cache_root() / "meta" / f"{digest}.json"


def enabled() -> bool:
    return os.environ.get("NOVIUM_METADATA_CACHE", "1").strip().lower() not in (
        "0", "false", "no", "off")


def get(key: str, ttl: float, loader: Callable[[], T]) -> T:
    """Return cached data for ``key``, calling ``loader`` on a miss/expiry."""
    if not enabled():
        return loader()
    path = _path_for(key)
    try:
        if path.is_file() and time.time() - path.stat().st_mtime < ttl:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "value" in data:
                return data["value"]  # type: ignore[return-value]
    except (OSError, ValueError, TypeError):
        pass
    value = loader()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="meta-", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"__key": key, "value": value}, handle, sort_keys=True)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        pass
    return value


def invalidate(key: str) -> None:
    """Remove one cached entry (best effort)."""
    with contextlib.suppress(OSError):
        _path_for(key).unlink(missing_ok=True)


def invalidate_prefix(prefix: str) -> int:
    """Drop every entry whose original key starts with ``prefix``.

    Entry filenames are hashed, so the key is recorded inside each file and
    scanned here. Used after publishing to a registry.
    """
    removed = 0
    with contextlib.suppress(OSError):
        for path in (cache_root() / "meta").glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and str(data.get("__key", "")).startswith(prefix):
                    path.unlink(missing_ok=True)
                    removed += 1
            except (OSError, ValueError, TypeError):
                continue
    return removed


__all__ = ["cache_root", "enabled", "get", "invalidate", "invalidate_prefix"]
