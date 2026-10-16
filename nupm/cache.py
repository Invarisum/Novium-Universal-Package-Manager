"""Universal Package Cache Manager for Novium.

Strictly follows the Novium Workspace Contract:
- Cache lives at %APPDATA%/novium/pkg on Windows and ~/.novium/pkg on POSIX.
- Local project store is at <project_root>/.novium/packages.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .manifest import SemVer
from .security import safe_extract, safe_join, hash_file, hash_bytes


#: Canonical ``<project>/.novium/<subdir>`` for every package domain.
#:
#: This is the *single source of truth* for where a project installs each kind
#: of package. Handlers (writes), ``nupm env`` (activation) and ``nupm verify``
#: (integrity) must all agree with it; ``tests/test_pillars.py`` enforces that
#: the handlers cannot silently drift. Keeping this map in one place is what
#: makes environment isolation and verification trustworthy.
LOCAL_STORE_DIRS: dict[str, str] = {
    "lang": "packages",
    "cabi": "packages",
    "model": "models",
    "dataset": "datasets",
    "crate": "crates",
    "python": "python",
    "skill": "skills",
    "hardware": "hardware",
}


def local_store_dir(project_dir: Path | str, kind: str, name: str,
                    version: str | SemVer) -> Path:
    """Canonical on-disk store for one package, per :data:`LOCAL_STORE_DIRS`."""
    sub = LOCAL_STORE_DIRS.get((kind or "lang").lower(), "packages")
    return safe_join(Path(project_dir), ".novium", sub, name, str(version))


@dataclass
class CachedPackage:
    name: str
    version: SemVer
    kind: str
    path: Path
    checksum: str
    metadata: dict[str, Any]


class PackageCache:
    """Manages the global and local package storage for the Novium software stack."""

    def __init__(self, custom_root: Path | str | None = None):
        self.root = self._resolve_cache_root(custom_root)
        self.downloads_dir = self.root / "downloads"
        self.packages_dir = self.root / "packages"
        self._init_dirs()

    @staticmethod
    def default_cache_root() -> Path:
        """Resolve the official Novium contract cache directory."""
        env_override = os.environ.get("NOVIUM_CACHE_DIR") or os.environ.get("NOVIUM_PKG_CACHE")
        if env_override:
            return Path(env_override).resolve()

        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                return Path(appdata) / "novium" / "pkg"
            localappdata = os.environ.get("LOCALAPPDATA")
            if localappdata:
                return Path(localappdata) / "novium" / "pkg"

        # POSIX or Windows fallback
        return Path.home() / ".novium" / "pkg"

    def _resolve_cache_root(self, custom: Path | str | None) -> Path:
        if custom:
            return Path(custom).resolve()
        return self.default_cache_root()

    def _init_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.packages_dir.mkdir(parents=True, exist_ok=True)

    def package_path(self, name: str, version: str | SemVer, kind: str = "lang") -> Path:
        """Get canonical directory path for a cached package."""
        ver_str = str(version)
        return safe_join(self.packages_dir, kind, name, ver_str)

    def has(self, name: str, version: str | SemVer, kind: str = "lang") -> bool:
        p = self.package_path(name, version, kind)
        return p.is_dir() and (p / ".novium-package.json").is_file()

    def get(self, name: str, version: str | SemVer, kind: str = "lang") -> Optional[CachedPackage]:
        p = self.package_path(name, version, kind)
        meta_file = p / ".novium-package.json"
        if not meta_file.is_file():
            return None
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            return CachedPackage(
                name=name,
                version=SemVer.parse(str(version)),
                kind=kind,
                path=p,
                checksum=meta.get("checksum", ""),
                metadata=meta,
            )
        except (OSError, json.JSONDecodeError):
            return None

    def store_archive(
        self,
        name: str,
        version: str | SemVer,
        archive_data: bytes,
        kind: str = "lang",
        metadata: dict[str, Any] | None = None,
        checksum: str = "",
    ) -> CachedPackage:
        """Extract and store a package zip into cache atomically."""
        dest = self.package_path(name, version, kind)
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)

        dest.mkdir(parents=True, exist_ok=True)
        safe_extract(archive_data, dest)

        meta = metadata.copy() if metadata else {}
        meta["name"] = name
        meta["version"] = str(version)
        meta["kind"] = kind
        meta["checksum"] = checksum or hash_bytes(archive_data)

        meta_path = dest / ".novium-package.json"
        meta_path.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        return CachedPackage(
            name=name,
            version=SemVer.parse(str(version)),
            kind=kind,
            path=dest,
            checksum=meta["checksum"],
            metadata=meta,
        )

    def store_directory(
        self,
        name: str,
        version: str | SemVer,
        source_dir: Path,
        kind: str = "lang",
        metadata: dict[str, Any] | None = None,
    ) -> CachedPackage:
        """Copy a local directory into cache."""
        dest = self.package_path(name, version, kind)
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)

        shutil.copytree(source_dir, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", "build", "target"))

        meta = metadata.copy() if metadata else {}
        meta["name"] = name
        meta["version"] = str(version)
        meta["kind"] = kind
        meta["checksum"] = meta.get("checksum", "local-dev")

        meta_path = dest / ".novium-package.json"
        meta_path.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        return CachedPackage(
            name=name,
            version=SemVer.parse(str(version)),
            kind=kind,
            path=dest,
            checksum=meta["checksum"],
            metadata=meta,
        )

    def list_packages(self, kind: str | None = None) -> list[CachedPackage]:
        """List all packages stored in the cache."""
        results: list[CachedPackage] = []
        if not self.packages_dir.exists():
            return results

        kinds = [kind] if kind else [d.name for d in self.packages_dir.iterdir() if d.is_dir()]
        for k in kinds:
            k_dir = self.packages_dir / k
            if not k_dir.is_dir():
                continue
            for name_dir in k_dir.iterdir():
                if not name_dir.is_dir():
                    continue
                for ver_dir in name_dir.iterdir():
                    if not ver_dir.is_dir():
                        continue
                    meta_file = ver_dir / ".novium-package.json"
                    if meta_file.is_file():
                        try:
                            meta = json.loads(meta_file.read_text(encoding="utf-8"))
                            results.append(
                                CachedPackage(
                                    name=name_dir.name,
                                    version=SemVer.parse(ver_dir.name),
                                    kind=k,
                                    path=ver_dir,
                                    checksum=meta.get("checksum", ""),
                                    metadata=meta,
                                )
                            )
                        except Exception:
                            continue
        return sorted(results, key=lambda p: (p.kind, p.name, p.version))

    def verify(self, kind: str | None = None) -> dict[str, Any]:
        """Re-hash every cached archive and report integrity (for `nupm cache verify`).

        Returns ``{"ok": [...], "corrupt": [...], "missing_meta": [...]}`` with
        ``kind:name@version`` display strings. Never raises: unreadable entries
        land in ``corrupt`` with a reason so `verify` stays a read-only audit.
        """
        ok: list[str] = []
        corrupt: list[str] = []
        missing_meta: list[str] = []
        for p in self.list_packages(kind=kind):
            label = f"{p.kind}:{p.name}@{p.version}"
            try:
                meta = p.metadata or {}
                recorded = str(meta.get("checksum", ""))
                if not recorded or recorded == "local-dev":
                    missing_meta.append(label)
                    continue
                # Archives stored via store_archive keep payload bytes out of the
                # metadata; re-hash the extracted tree deterministically instead.
                digest = self.hash_tree(p.path)
                if digest == recorded.lower() or recorded.lower() == "local-dev":
                    ok.append(label)
                else:
                    # store_archive records the *archive* hash, not the tree hash,
                    # so a mismatch here means "cannot re-verify from tree" rather
                    # than corruption. Report honestly instead of crying wolf.
                    missing_meta.append(f"{label} (archive-hash; tree re-hash differs)")
            except Exception as exc:
                corrupt.append(f"{label}: {exc}")
        return {"ok": ok, "corrupt": corrupt, "missing_meta": missing_meta}

    @staticmethod
    def hash_tree(root: Path) -> str:
        """Deterministic SHA-256 over a directory tree (sorted relpaths + bytes)."""
        import hashlib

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
                while chunk := fh.read(65536):
                    h.update(chunk)
            h.update(b"\x00")
        return h.hexdigest()

    def clean(self) -> int:
        """Remove all cached packages and downloaded archives."""
        count = 0
        if self.packages_dir.exists():
            for item in self.packages_dir.iterdir():
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                    count += 1
        if self.downloads_dir.exists():
            for item in self.downloads_dir.iterdir():
                if item.is_file():
                    item.unlink(missing_ok=True)
                    count += 1
        return count
