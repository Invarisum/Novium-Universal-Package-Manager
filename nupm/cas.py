"""Content-addressed object store with hardlink materialization for NUPM.

Extracted package trees are stored **once** under their content hash (see
:func:`hash_tree`) and then hardlinked into each project store, so N projects
sharing a dependency occupy a single copy on disk (the pnpm/Nix approach). When
a hardlink is impossible — a different volume, a non-NTFS/FAT filesystem — the
materialization transparently falls back to a byte copy.

Objects are immutable by convention. Store writes already hold the cache
``FileLock``, so two installs cannot corrupt or half-write an object: it is
built in a private temp directory and atomically renamed into place.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
from pathlib import Path
from uuid import uuid4

from .guard import SecurityError

_HEXDIGITS = set("0123456789abcdef")


def hash_tree(root: Path | str) -> str:
    """Deterministic SHA-256 over a directory tree (sorted relpaths + bytes).

    The per-store marker ``.novium-package.json`` is ignored so that a store
    directory and its backing object hash identically.
    """
    h = hashlib.sha256()
    base = Path(root).resolve()
    files = sorted((p for p in base.rglob("*") if p.is_file()),
                   key=lambda p: p.relative_to(base).as_posix())
    for f in files:
        rel = f.relative_to(base).as_posix()
        if rel == ".novium-package.json":
            continue
        h.update(rel.encode("utf-8") + b"\x00")
        with open(f, "rb") as fh:
            while chunk := fh.read(1 << 20):
                h.update(chunk)
        h.update(b"\x00")
    return h.hexdigest()


def _is_digest(name: str) -> bool:
    return len(name) == 64 and set(name) <= _HEXDIGITS


def _tree_bytes(root: Path) -> int:
    total = 0
    for f in root.rglob("*"):
        if f.is_file():
            with contextlib.suppress(OSError):
                total += f.stat().st_size
    return total


class ContentStore:
    """Global content-addressed store (``<cache>/objects/sha256/<aa>/<hash>``)."""

    def __init__(self, cache_root: Path | str):
        self.root = Path(cache_root)
        self.objects_dir = self.root / "objects" / "sha256"
        self.objects_dir.mkdir(parents=True, exist_ok=True)

    def object_path(self, digest: str) -> Path:
        d = digest.lower()
        return self.objects_dir / d[:2] / d

    def has(self, digest: str) -> bool:
        return self.object_path(digest).is_dir()

    def put_tree(self, source_dir: Path | str) -> str:
        """Store the tree at ``source_dir``; return its content digest.

        Idempotent: if the object already exists it is left untouched.
        """
        src = Path(source_dir)
        digest = hash_tree(src)
        obj = self.object_path(digest)
        if obj.is_dir():
            return digest

        obj.parent.mkdir(parents=True, exist_ok=True)
        tmp = obj.parent / f".tmp-{uuid4().hex}"
        shutil.copytree(src, tmp)
        try:
            tmp.rename(obj)
        except OSError:
            if not obj.is_dir():       # a real failure, not a lost race
                shutil.rmtree(tmp, ignore_errors=True)
                raise
            shutil.rmtree(tmp, ignore_errors=True)
        return digest

    def link_into(self, dest: Path | str, digest: str) -> None:
        """Hardlink the object tree into ``dest`` (byte-copy on link failure)."""
        obj = self.object_path(digest)
        if not obj.is_dir():
            raise FileNotFoundError(f"content object {digest} is missing")
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        for src in sorted(obj.rglob("*"), key=lambda p: p.as_posix()):
            rel = src.relative_to(obj)
            target = dest / rel
            if src.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            # exists() follows symlinks and is False for dangling ones; without
            # this check a pre-planted symlink survives and copy2 writes through it.
            if target.is_symlink() or target.exists():
                target.unlink()
            try:
                os.link(src, target)
            except OSError:
                if target.is_symlink():
                    raise SecurityError(f"refusing to write through symlink: {target}") from None
                shutil.copy2(src, target)

    def iter_objects(self) -> list[Path]:
        if not self.objects_dir.exists():
            return []
        found: list[Path] = []
        for prefix in sorted(self.objects_dir.iterdir()):
            if not prefix.is_dir():
                continue
            for obj in sorted(prefix.iterdir()):
                if obj.is_dir() and _is_digest(obj.name):
                    found.append(obj)
        return found

    def verify(self) -> dict[str, list[str]]:
        """Re-hash every object and report those whose name no longer matches."""
        ok: list[str] = []
        corrupt: list[str] = []
        for obj in self.iter_objects():
            try:
                actual = hash_tree(obj)
            except Exception as exc:  # pragma: no cover - defensive
                corrupt.append(f"{obj.name[:16]}...: {exc}")
                continue
            if actual == obj.name:
                ok.append(obj.name)
            else:
                corrupt.append(
                    f"{obj.name[:16]}...: mismatch (recomputed {actual[:16]}...)")
        return {"ok": ok, "corrupt": corrupt}

    def stats(self) -> dict[str, int]:
        """Object count and on-disk bytes (hardlink-shared, counted once)."""
        objects = self.iter_objects()
        return {"count": len(objects), "bytes": sum(_tree_bytes(o) for o in objects)}

    def prune(self, referenced: set[str], dry_run: bool = False) -> dict[str, int | bool]:
        """Remove objects whose digest is not in ``referenced`` (mark & sweep).

        Safe for hardlinked project stores: deleting an object only drops the
        store's own directory entries — any project that linked from it keeps
        its data through its own links. Incomplete ``.tmp-*`` objects are always
        cleared.
        """
        referenced = {d.lower() for d in referenced}
        removed = kept = freed = tmp_removed = 0
        if not self.objects_dir.exists():
            return {"removed": 0, "kept": 0, "bytes": 0,
                    "tmp_removed": 0, "dryRun": dry_run}

        for prefix in sorted(self.objects_dir.iterdir()):
            if not prefix.is_dir():
                continue
            for entry in sorted(prefix.iterdir()):
                if entry.name.startswith(".tmp-"):
                    if not dry_run:
                        shutil.rmtree(entry, ignore_errors=True)
                    tmp_removed += 1
                    continue
                if not entry.is_dir() or not _is_digest(entry.name):
                    continue
                if entry.name in referenced:
                    kept += 1
                    continue
                size = _tree_bytes(entry)
                if not dry_run:
                    shutil.rmtree(entry, ignore_errors=True)
                removed += 1
                freed += size
            if not dry_run and prefix.is_dir() and not any(prefix.iterdir()):
                with contextlib.suppress(OSError):
                    prefix.rmdir()
        return {"removed": removed, "kept": kept, "bytes": freed,
                "tmp_removed": tmp_removed, "dryRun": dry_run}
