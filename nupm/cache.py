"""Universal Package Cache Manager for Novium.

Strictly follows the Novium Workspace Contract:
- Cache lives at %APPDATA%/novium/pkg on Windows and ~/.novium/pkg on POSIX.
- Local project store is at <project_root>/.novium/packages.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cas import ContentStore, hash_tree
from .locking import FileLock
from .manifest import SemVer
from .security import hash_bytes, hash_file, safe_extract, safe_extract_file, safe_join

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
        self.lock_path = self.root / ".novium-cache.lock"
        self.content = ContentStore(self.root)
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
        from .guard import harden_permissions

        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError):
            pass
        try:
            self.downloads_dir.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError):
            pass
        try:
            self.packages_dir.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError):
            pass
        for path in (self.root, self.downloads_dir, self.packages_dir):
            try:
                harden_permissions(path)
            except (OSError, PermissionError):
                pass

    def package_path(self, name: str, version: str | SemVer, kind: str = "lang") -> Path:
        """Get canonical directory path for a cached package."""
        from .guard import safe_resolve

        ver_str = str(version)
        return safe_resolve(self.packages_dir, Path(str(kind)) / str(name) / ver_str)

    @staticmethod
    def _clear_dest(dest: Path) -> None:
        """Remove a destination even when it is a symlink (rmtree refuses those)."""
        if dest.is_symlink():
            dest.unlink()
        elif dest.exists():
            shutil.rmtree(dest, ignore_errors=True)

    @staticmethod
    def _content_ok(p: Path, meta: dict[str, Any]) -> bool:
        """Reject cache entries whose files no longer match the recorded hash."""
        expected = str(meta.get("contentHash", ""))
        if not expected:
            return True
        try:
            return hash_tree(p) == expected
        except Exception:
            return False

    def _writable_package_path(self, name: str, version: str | SemVer,
                               kind: str = "lang") -> Path:
        """Path used for writes: validate textually, allow a final symlink so
        _clear_dest can remove it (safe_join/safe_resolve would resolve first
        and reject before cleanup)."""
        from .guard import SecurityError

        parts = [str(kind), str(name), str(version)]
        for part in parts:
            value = part.replace("\\", "/")
            if (".." in value.split("/") or "\x00" in value
                    or value.startswith("/")
                    or (len(value) > 1 and value[1] == ":" and value[0].isalpha())):
                raise SecurityError(f"unsafe package path component: {part!r}")
        path = self.packages_dir.joinpath(*parts)
        for parent in (self.packages_dir / part for part in parts[:-1]):
            if parent.is_symlink():
                raise SecurityError(f"symlink in package path: {parent}")
        return path

    def has(self, name: str, version: str | SemVer, kind: str = "lang") -> bool:
        p = self.package_path(name, version, kind)
        if not p.is_dir() or not (p / ".novium-package.json").is_file():
            return False
        try:
            meta = json.loads((p / ".novium-package.json").read_text(encoding="utf-8"))
        except Exception:
            return False
        return isinstance(meta, dict) and self._content_ok(p, meta)

    def get(self, name: str, version: str | SemVer, kind: str = "lang") -> CachedPackage | None:
        p = self.package_path(name, version, kind)
        meta_file = p / ".novium-package.json"
        if not meta_file.is_file():
            return None
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or not self._content_ok(p, meta):
                return None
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
        """Extract a package zip into the content store and link it into place.

        The extracted tree is content-addressed (one copy globally) and
        hardlinked into this package's store directory.
        """
        dest = self._writable_package_path(name, version, kind)
        with FileLock(self.lock_path):
            tmp = Path(tempfile.mkdtemp(prefix="nupm-cas-", dir=self.root))
            try:
                safe_extract(archive_data, tmp)
                digest = self.content.put_tree(tmp)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

            self._clear_dest(dest)
            self.content.link_into(dest, digest)

            meta = metadata.copy() if metadata else {}
            meta["name"] = name
            meta["version"] = str(version)
            meta["kind"] = kind
            meta["checksum"] = checksum or meta.get("checksum") or hash_bytes(archive_data)
            meta["contentHash"] = digest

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

    def store_archive_file(
        self,
        name: str,
        version: str | SemVer,
        archive_path: Path | str,
        kind: str = "lang",
        metadata: dict[str, Any] | None = None,
        checksum: str = "",
    ) -> CachedPackage:
        """Extract a package zip from a file on disk into the content store and
        link it into place. Never buffers the whole archive in memory.

        The extracted tree is content-addressed (one copy globally) and
        hardlinked into this package's store directory.
        """
        dest = self._writable_package_path(name, version, kind)
        src = Path(archive_path)
        with FileLock(self.lock_path):
            tmp = Path(tempfile.mkdtemp(prefix="nupm-cas-", dir=self.root))
            try:
                safe_extract_file(src, tmp)
                digest = self.content.put_tree(tmp)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

            self._clear_dest(dest)
            self.content.link_into(dest, digest)

            meta = metadata.copy() if metadata else {}
            meta["name"] = name
            meta["version"] = str(version)
            meta["kind"] = kind
            meta["checksum"] = checksum or meta.get("checksum") or hash_file(src)
            meta["contentHash"] = digest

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
        """Content-address a local directory and hardlink it into the store."""
        dest = self._writable_package_path(name, version, kind)
        with FileLock(self.lock_path):
            digest = self.content.put_tree(source_dir)

            self._clear_dest(dest)
            self.content.link_into(dest, digest)

            meta = metadata.copy() if metadata else {}
            meta["name"] = name
            meta["version"] = str(version)
            meta["kind"] = kind
            meta["checksum"] = meta.get("checksum", "local-dev")
            meta["contentHash"] = digest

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
                content_hash = str(meta.get("contentHash", ""))
                if content_hash:
                    # Content-addressed store: re-hash the tree and compare to
                    # the recorded digest — a true integrity check.
                    if hash_tree(p.path) == content_hash:
                        ok.append(label)
                    else:
                        corrupt.append(f"{label}: content hash mismatch")
                    continue
                recorded = str(meta.get("checksum", ""))
                if not recorded or recorded == "local-dev":
                    missing_meta.append(label)
                    continue
                # Legacy store: recorded the *archive* hash, not the tree hash,
                # so a tree mismatch means "cannot re-verify", not corruption.
                digest = hash_tree(p.path)
                if digest == recorded.lower() or recorded.lower() == "local-dev":
                    ok.append(label)
                else:
                    missing_meta.append(f"{label} (archive-hash; tree re-hash differs)")
            except Exception as exc:
                corrupt.append(f"{label}: {exc}")
        return {"ok": ok, "corrupt": corrupt, "missing_meta": missing_meta}

    def verify_objects(self) -> dict[str, list[str]]:
        """Re-hash every content object; report any whose digest drifted."""
        return self.content.verify()

    def gc(self, dry_run: bool = False) -> dict[str, Any]:
        """Mark-and-sweep the content store against cached-package references.

        An object is kept when some cached package's ``.novium-package.json``
        records it as its ``contentHash``. Orphans (removed packages, aborted
        installs) are pruned. Hardlinked project stores are unaffected — their
        files survive on their own links.
        """
        with FileLock(self.lock_path):
            # Scan references under the same lock used by store/install so a
            # concurrent install cannot have its new object swept as an orphan.
            referenced: set[str] = set()
            if self.packages_dir.exists():
                for meta_file in self.packages_dir.rglob(".novium-package.json"):
                    with contextlib.suppress(OSError, json.JSONDecodeError):
                        data = json.loads(meta_file.read_text(encoding="utf-8"))
                        digest = str(data.get("contentHash", ""))
                        if digest:
                            referenced.add(digest.lower())
            return self.content.prune(referenced, dry_run=dry_run)

    def export_archive(self, out_path: Path | str) -> Path:
        """Write the whole cache (packages + objects) to a gzip tarball.

        Seeds a hermetic/offline CI cache: import it on the build host, then
        install with ``--offline``/``--frozen`` and touch no network.
        """
        import tarfile

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(self.lock_path), tarfile.open(out, "w:gz") as tar:
            for sub in ("packages", "objects"):
                d = self.root / sub
                if d.is_dir():
                    tar.add(d, arcname=sub)
        return out

    def import_archive(self, path: Path | str) -> dict[str, int]:
        """Extract a cache tarball into this cache root; return entry counts.

        Members are confined to ``packages/`` and ``objects/`` (no absolute or
        ``..`` paths), so a hostile archive cannot escape the cache root.
        """
        import tarfile

        src = Path(path)
        if not src.is_file():
            raise FileNotFoundError(f"cache archive not found: {src}")
        with FileLock(self.lock_path), tarfile.open(src, "r:*") as tar:
            for member in tar.getmembers():
                parts = [p for p in member.name.replace("\\", "/").split("/")
                         if p not in ("", ".")]
                allowed = ("packages", "objects", "share.json", "manifest.json")
                if not parts or parts[0] not in allowed or ".." in parts:
                    raise ValueError(f"refusing unsafe archive member: {member.name}")
                # Symlinks can escape the cache; hardlinks are legitimate in a
                # content-addressed store but their target must also be confined.
                if member.issym():
                    raise ValueError(f"refusing symlink archive member: {member.name}")
                if member.islnk():
                    link_parts = [p for p in member.linkname.replace("\\", "/").split("/")
                                  if p not in ("", ".")]
                    if (not link_parts or link_parts[0] not in ("packages", "objects")
                            or ".." in link_parts):
                        raise ValueError(f"refusing unsafe hardlink target: {member.linkname}")
                elif not (member.isfile() or member.isdir()):
                    raise ValueError(f"refusing special archive member: {member.name}")
            try:
                tar.extractall(self.root, filter="data")  # Python >= 3.12
            except TypeError:  # pragma: no cover - older interpreters
                for member in tar.getmembers():
                    dest = self.root / member.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if member.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    source = tar.extractfile(member)
                    if source is None:
                        continue
                    with source, dest.open("wb") as target:
                        shutil.copyfileobj(source, target)
        return {"packages": len(self.list_packages()),
                "objects": len(self.content.iter_objects())}

    @staticmethod
    def hash_tree(root: Path) -> str:
        """Deterministic SHA-256 over a directory tree (see :func:`nupm.cas.hash_tree`)."""
        return hash_tree(root)

    def clean(self, dry_run: bool = False, all: bool = False) -> int:
        """Remove cached packages, content objects and downloaded archives.

        With ``all=True`` also removes downloaded archives and content objects.
        With ``dry_run=True`` reports what would be removed without deleting.
        """
        count = 0
        if self.packages_dir.exists():
            for item in self.packages_dir.iterdir():
                if item.is_dir():
                    if dry_run:
                        print(f"  [would] remove {item}")
                    else:
                        shutil.rmtree(item, ignore_errors=True)
                    count += 1
        objects_root = self.content.objects_dir.parent
        if objects_root.exists():
            for item in objects_root.iterdir():
                if item.is_dir():
                    if dry_run:
                        print(f"  [would] remove {item}")
                    else:
                        shutil.rmtree(item, ignore_errors=True)
                    count += 1
        if (all or dry_run) and self.downloads_dir.exists():
            for item in self.downloads_dir.iterdir():
                if item.is_file():
                    if dry_run:
                        print(f"  [would] remove {item}")
                    else:
                        item.unlink(missing_ok=True)
                    count += 1
        return count
