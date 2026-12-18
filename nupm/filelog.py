"""Git-like per-file history for everything NUPM writes.

Before NUPM mutates a file it calls :func:`snapshot`, which stores the
*previous* content in a content-addressed, gzip-compressed history store
(``$NOVIUM_HOME/history`` by default) together with metadata (timestamp,
command, size, sha256). Deletions are recorded as tombstones so
``nupm restore`` can bring back files that ``nupm clean`` removed.

- ``nupm log [path]``  — history for one file, or the recent global tail.
- ``nupm restore <path> [--to N]`` — restore the Nth-newest snapshot
  (0 = most recent backup). Restoring is itself snapshot, so it is
  always undoable.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

#: How many snapshots to keep per file (oldest are pruned).
KEEP_PER_FILE = 25

#: How many entries the global ``nupm log`` tail shows by default.
DEFAULT_TAIL = 30


def history_root() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    base = Path(root).expanduser() if root else Path.home() / ".novium"
    return base / "history"


def _file_key(path: Path) -> str:
    """Stable key for an absolute path (hash, so no PII in dir names)."""
    return hashlib.sha256(str(path).replace("\\", "/").lower().encode(
        "utf-8")).hexdigest()[:20]


def _file_dir(path: Path) -> Path:
    return history_root() / _file_key(path)


def _index_file() -> Path:
    return history_root() / "index.jsonl"


def _append_jsonl(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def snapshot(path: Path | str, command: str = "") -> dict[str, Any] | None:
    """Record the current content of ``path`` before NUPM overwrites it.

    Returns the stored entry, or ``None`` when history is disabled
    (``NOVIUM_HISTORY=0``).
    """
    if os.environ.get("NOVIUM_HISTORY", "").strip().lower() in ("0", "false"):
        return None
    target = Path(path)
    exists = target.is_file()
    content = target.read_bytes() if exists else None
    ts = time.time()
    entry: dict[str, Any] = {
        "path": str(target),
        "command": command,
        "ts": ts,
        "deleted": not exists,
        "bytes": len(content) if content is not None else 0,
        "sha256": hashlib.sha256(content).hexdigest() if content else "",
    }
    if content is not None:
        fdir = _file_dir(target)
        fdir.mkdir(parents=True, exist_ok=True)
        seq = len(_read_jsonl(fdir / "meta.jsonl"))
        blob = fdir / f"{seq:04d}.json.gz"
        blob.write_bytes(gzip.compress(content))
        entry["seq"] = seq

    _append_jsonl(_file_dir(target) / "meta.jsonl", entry)
    index_entry = {k: entry[k] for k in ("path", "command", "ts",
                                         "deleted", "bytes", "sha256")}
    _append_jsonl(_index_file(), index_entry)
    _prune(target)
    return entry


def _prune(path: Path) -> None:
    meta_path = _file_dir(path) / "meta.jsonl"
    entries = _read_jsonl(meta_path)
    if len(entries) <= KEEP_PER_FILE:
        return
    keep = entries[-KEEP_PER_FILE:]
    live_seqs = {e["seq"] for e in keep if "seq" in e}
    import contextlib

    for e in entries:
        seq = e.get("seq")
        if seq is not None and seq not in live_seqs:
            blob = _file_dir(path) / f"{seq:04d}.json.gz"
            with contextlib.suppress(OSError):
                blob.unlink()
    meta_path.write_text(
        "".join(json.dumps(e, sort_keys=True) + "\n" for e in keep),
        encoding="utf-8")


def entries_for(path: Path | str) -> list[dict[str, Any]]:
    """Snapshot metadata for one file, newest first."""
    return list(reversed(_read_jsonl(_file_dir(Path(path)) / "meta.jsonl")))


def recent(limit: int = DEFAULT_TAIL) -> list[dict[str, Any]]:
    """Newest-first tail of everything NUPM has snapshotted."""
    return list(reversed(_read_jsonl(_index_file())[-limit:]))


def read_snapshot(entry: dict[str, Any]) -> bytes | None:
    """Stored bytes for an entry; ``None`` for tombstones (deleted files)."""
    seq = entry.get("seq")
    if seq is None:
        return None
    blob = _file_dir(Path(entry["path"])) / f"{seq:04d}.json.gz"
    try:
        return gzip.decompress(blob.read_bytes())
    except OSError:
        return None


def restore(path: Path | str, *, offset: int = 0,
            command: str = "") -> dict[str, Any]:
    """Restore ``path`` from its Nth-newest snapshot (0 = latest backup).

    The current content is snapshotted first, so a restore is always
    undoable with another restore.
    """
    target = Path(path)
    history = entries_for(target)
    if offset >= len(history):
        return {"restored": False,
                "error": f"only {len(history)} snapshot(s) available"}
    entry = history[offset]
    # Preserve whatever is on disk now before overwriting/deleting it.
    if target.is_file() or target.exists():
        snapshot(target, command=f"restore:{offset} (pre-restore)")
    data = read_snapshot(entry)
    if data is None:
        # Tombstone: the snapshotted state was "file absent".
        try:
            target.unlink()
        except OSError as exc:
            return {"restored": False, "error": str(exc)}
        return {"restored": True, "deleted": True, "from_ts": entry["ts"],
                "command": entry.get("command", "")}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"restored": True, "deleted": False, "from_ts": entry["ts"],
            "bytes": len(data), "sha256": entry.get("sha256", ""),
            "command": entry.get("command", "")}
