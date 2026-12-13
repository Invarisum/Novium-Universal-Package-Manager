"""Novium runtime version manager.

Manages Novium runtime toolchains (novium-lang, novium-runtime, novium-compiler,
etc.) installed globally alongside NUPM. Run times are versioned, content-addressed,
and one is marked active so `nupm r` / `nupm b` can resolve against it.

Database: ``~/.novium/runtimes`` (overridable via ``NOVIUM_RUNTIMES_DIR``).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cas import hash_tree
from .handlers.base import copy_tree
from .security import hash_file

DEFAULT_RUNTIMES_DIR = Path.home() / ".novium" / "runtimes"
CURRENT_FILE = "current.json"


def runtimes_dir() -> Path:
    env = os.environ.get("NOVIUM_RUNTIMES_DIR")
    return Path(env).resolve() if env else DEFAULT_RUNTIMES_DIR


def _now() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@dataclass
class RuntimeEntry:
    name: str
    version: str
    kind: str  # "lang", "runtime", "compiler", "emulator"
    path: Path
    checksum: str
    installed_at: str = field(default_factory=_now)
    active: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "path": str(self.path),
            "checksum": self.checksum,
            "installed_at": self.installed_at,
            "active": self.active,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuntimeEntry:
        return cls(
            name=str(data.get("name", "")),
            version=str(data.get("version", "")),
            kind=str(data.get("kind", "runtime")),
            path=Path(str(data.get("path", ""))),
            checksum=str(data.get("checksum", "")),
            installed_at=str(data.get("installed_at", _now())),
            active=bool(data.get("active", False)),
        )


def load_runtimes() -> dict[str, RuntimeEntry]:
    root = runtimes_dir()
    index = root / "index.json"
    if not index.is_file():
        return {}
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, RuntimeEntry] = {}
    for key, item in (data.get("runtimes") or {}).items():
        if isinstance(item, dict):
            out[key] = RuntimeEntry.from_dict(item)
    return out


def save_runtimes(runtimes: dict[str, RuntimeEntry]) -> Path:
    root = runtimes_dir()
    root.mkdir(parents=True, exist_ok=True)
    payload = {"runtimes": {k: v.to_dict() for k, v in runtimes.items()}}
    index = root / "index.json"
    tmp = index.with_name(index.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(index)
    return index


def runtime_key(name: str, version: str, kind: str) -> str:
    return f"{kind}:{name}@{version}"


def runtime_checksum(source: str | Path) -> str:
    p = Path(source)
    if p.is_dir():
        return hash_tree(p)
    return hash_file(p)


def install_runtime(
    name: str,
    version: str,
    source: str | Path,
    kind: str = "runtime",
    set_active: bool = False,
) -> RuntimeEntry:
    """Install a Novium runtime from a local path or URL into the runtimes store."""
    runtimes = load_runtimes()
    key = runtime_key(name, version, kind)
    if key in runtimes:
        raise ValueError(f"runtime {key} already installed")

    root = runtimes_dir()
    dest = root / kind / name / version
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)

    src = Path(source)
    if src.exists():
        copy_tree(src, dest)
        checksum = runtime_checksum(src)
    else:
        # Treat as URL: download to a temp file/dir.
        with tempfile.TemporaryDirectory(prefix="nupm-rt-") as td:
            tmp_path = Path(td) / "runtime"
            tmp_path.write_bytes(urllib.request.urlopen(str(source), timeout=120).read())
            # If it's an archive, extract; otherwise use as-is.
            import zipfile

            from .security import safe_extract_file

            if zipfile.is_zipfile(tmp_path):
                extract_dir = Path(td) / "extract"
                extract_dir.mkdir()
                safe_extract_file(tmp_path, extract_dir)
                entries = [e for e in extract_dir.iterdir() if e.is_dir()]
                rt_root = entries[0] if len(entries) == 1 else extract_dir
                copy_tree(rt_root, dest)
                checksum = runtime_checksum(rt_root)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(tmp_path, dest)
                checksum = hash_file(tmp_path)

    entry = RuntimeEntry(
        name=name,
        version=version,
        kind=kind,
        path=dest,
        checksum=checksum,
        active=False,
    )
    runtimes[key] = entry

    if set_active:
        _set_active_runtime(runtimes, key)

    save_runtimes(runtimes)
    return entry


def _set_active_runtime(runtimes: dict[str, RuntimeEntry], key: str) -> None:
    for entry in runtimes.values():
        entry.active = (entry is runtimes[key])
    save_runtimes(runtimes)


def list_runtimes(active_only: bool = False) -> list[RuntimeEntry]:
    runtimes = load_runtimes()
    entries = list(runtimes.values())
    if active_only:
        entries = [e for e in entries if e.active]
    return sorted(entries, key=lambda e: (e.kind, e.name, e.version))


def get_active_runtime() -> RuntimeEntry | None:
    for e in list_runtimes():
        if e.active:
            return e
    return None


def use_runtime(name: str, version: str, kind: str = "runtime") -> RuntimeEntry:
    runtimes = load_runtimes()
    key = runtime_key(name, version, kind)
    if key not in runtimes:
        raise ValueError(f"runtime {key} not installed")
    _set_active_runtime(runtimes, key)
    return runtimes[key]


def remove_runtime(name: str, version: str, kind: str = "runtime") -> bool:
    runtimes = load_runtimes()
    key = runtime_key(name, version, kind)
    if key not in runtimes:
        return False
    entry = runtimes.pop(key)
    if entry.path.exists():
        shutil.rmtree(entry.path, ignore_errors=True)
    if entry.active:
        # Pick the newest of the *in-memory* remaining entries. Reloading from
        # disk here would still contain the entry just popped (KeyError), and
        # list_runtimes() sorts ascending, so [0] was the oldest, not newest.
        remaining = list(runtimes.values())
        if remaining:
            try:
                from .manifest import SemVer
                newest = max(remaining, key=lambda e: SemVer.parse(e.version))
            except Exception:
                newest = max(remaining, key=lambda e: e.version)
            _set_active_runtime(
                runtimes,
                runtime_key(newest.name, newest.version, newest.kind),
            )
        else:
            save_runtimes(runtimes)
    else:
        save_runtimes(runtimes)
    return True


def resolve_runtime_binary(kind: str, name: str = "novium") -> str | None:
    """Return the path to a runtime binary for the active (or named) runtime."""
    entry = get_active_runtime()
    if entry is None:
        return None
    bin_dir = entry.path / "bin"
    if not bin_dir.is_dir():
        return None
    for cand in (name, f"{name}.exe", f"{name}.cmd", f"{name}.ps1"):
        p = bin_dir / cand
        if p.is_file():
            return str(p)
    return None
