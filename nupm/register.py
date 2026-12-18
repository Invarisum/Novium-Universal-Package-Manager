"""Registered sources: local files/dirs and cloud URLs tracked across projects.

A *registered source* is a local path (``--register-local``) or a cloud URL
(``--register-cloud``) that NUPM watches by content checksum. When the source
changes, ``nupm register sync`` re-installs it into every project that uses it,
so an edit to one file propagates everywhere it is referenced.

Registrations are persisted to a single JSON database (default
``~/.novium/registered-sources.json``, overridable with
``NOVIUM_REGISTRATIONS_DIR``).
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cache import PackageCache
from .cas import hash_tree
from .lockfile import LockEntry, Lockfile
from .locking import FileLock
from .manifest import SemVer
from .security import hash_file, safe_extract_file

#: Default location for the registrations database.
DEFAULT_REGISTRATIONS_DIR = Path.home() / ".novium"

REGISTRATIONS_FILENAME = "registered-sources.json"

#: Fallback version for a registered source that carries no explicit version.
DEFAULT_VERSION = "1.0.0"


def registrations_path() -> Path:
    """Resolve the registrations file (overridable via NOVIUM_REGISTRATIONS_DIR)."""
    env_root = os.environ.get("NOVIUM_REGISTRATIONS_DIR")
    root = Path(env_root).resolve() if env_root else DEFAULT_REGISTRATIONS_DIR
    return root / REGISTRATIONS_FILENAME


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@dataclass
class RegisteredSource:
    """One watched source: name -> local path or cloud URL."""

    name: str
    source: str
    kind: str  # "local" or "cloud"
    checksum: str = ""
    registered_at: str = field(default_factory=_now)
    last_synced: str = ""
    #: Each entry: {"project", "package", "kind", "version"}.
    used_by: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "kind": self.kind,
            "checksum": self.checksum,
            "registered_at": self.registered_at,
            "last_synced": self.last_synced,
            "used_by": self.used_by,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RegisteredSource:
        return cls(
            name=str(data.get("name", "")),
            source=str(data.get("source", "")),
            kind=str(data.get("kind", "local")),
            checksum=str(data.get("checksum", "")),
            registered_at=str(data.get("registered_at", _now())),
            last_synced=str(data.get("last_synced", "")),
            used_by=list(data.get("used_by", [])),
        )


def load_registrations() -> dict[str, RegisteredSource]:
    """Load every registered source from the database."""
    path = registrations_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    sources: dict[str, RegisteredSource] = {}
    for name, item in (data.get("sources") or {}).items():
        if isinstance(item, dict):
            sources[name] = RegisteredSource.from_dict(item)
    return sources


def save_registrations(sources: dict[str, RegisteredSource]) -> Path:
    """Atomically persist the registrations database."""
    path = registrations_path()
    from .filelog import snapshot

    snapshot(path, command="register.save")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"sources": {name: s.to_dict() for name, s in sources.items()}}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    tmp.replace(path)
    return path


def source_checksum(source: str) -> str:
    """Content checksum of a local file/directory or a cloud URL.

    Local directory: hash the tree. Local file: hash the file. Cloud URL:
    download to a temporary file and hash it.
    """
    p = Path(source)
    if p.exists():
        if p.is_dir():
            return hash_tree(p)
        return hash_file(p)
    # Cloud URL.
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        with urllib.request.urlopen(source, timeout=60) as resp:
            tmp_path.write_bytes(resp.read())
        return hash_file(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def register_source(name: str, source: str, kind: str) -> RegisteredSource:
    """Register ``source`` (local path or cloud URL) under ``name``.

    Computes and stores the initial content checksum so future changes can be
    detected by :func:`sync_sources`.
    """
    sources = load_registrations()
    if name in sources:
        raise ValueError(f"source '{name}' is already registered")
    if kind not in ("local", "cloud"):
        raise ValueError(f"kind must be 'local' or 'cloud', got {kind!r}")
    if kind == "local" and not Path(source).exists():
        raise ValueError(f"local source does not exist: {source}")
    checksum = source_checksum(source)
    src = RegisteredSource(name=name, source=source, kind=kind,
                           checksum=checksum)
    sources[name] = src
    save_registrations(sources)
    return src


def remove_source(name: str) -> bool:
    """Remove a registered source. Returns True if it existed."""
    sources = load_registrations()
    if name not in sources:
        return False
    del sources[name]
    save_registrations(sources)
    return True


def list_sources() -> list[RegisteredSource]:
    """Return all registered sources, sorted by name."""
    return sorted(load_registrations().values(), key=lambda s: s.name)


def record_usage(source_name: str, project_dir: str, package: str,
                 kind: str, version: str) -> None:
    """Record that ``project_dir`` uses ``source_name`` for ``package``.

    ``register sync`` re-installs into every project listed here when a source
    changes.
    """
    sources = load_registrations()
    src = sources.get(source_name)
    if src is None:
        return
    entry = {
        "project": str(Path(project_dir).resolve()),
        "package": package,
        "kind": kind,
        "version": str(version),
    }
    if entry not in src.used_by:
        src.used_by.append(entry)
    sources[source_name] = src
    save_registrations(sources)


def _evict_cache(cache: PackageCache, name: str, version: str, kind: str) -> None:
    pkg_dir = cache.package_path(name, version, kind)
    if pkg_dir.is_dir():
        shutil.rmtree(pkg_dir, ignore_errors=True)


def _reinstall_source(project_dir: Path, name: str, version: str, kind: str,
                      source: str, cache: PackageCache) -> None:
    """Re-install one registered source into a project store from its live
    location, refreshing the cache, lockfile and manifest."""
    from .handlers import get_handler
    from .resolver import ResolvedNode

    # Evict the stale cached copy so the handler re-reads the live source.
    _evict_cache(cache, name, version, kind)

    if source.startswith("http://") or source.startswith("https://"):
        # Cloud source: download + content-address, then install from cache.
        tmp_dir = Path(tempfile.mkdtemp(prefix="nupm-register-"))
        try:
            archive_path = tmp_dir / "package"
            with urllib.request.urlopen(source, timeout=60) as resp:
                archive_path.write_bytes(resp.read())
            # Extract so the handler can consume a directory tree.
            extract_dir = tmp_dir / "extract"
            try:
                safe_extract_file(archive_path, extract_dir)
            except Exception:
                # Not an archive (or not extractable): wrap the single file in a
                # directory so store_directory / put_tree can consume it.
                wrapped = tmp_dir / "wrapped"
                wrapped.mkdir(parents=True, exist_ok=True)
                shutil.copy2(archive_path, wrapped / archive_path.name)
                extract_dir = wrapped
            cached = cache.store_directory(
                name, version, extract_dir,
                kind=kind,
                metadata={"source": source, "registered-source": name,
                          "url_installed": True,
                          "checksum": hash_file(archive_path)},
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        node = ResolvedNode(
            name=name, version=SemVer.parse(version), kind=kind,
            source=cached.path.as_posix(), checksum=cached.checksum,
            dependencies={},
            options={"source": source, "registered-source": name,
                     "url_installed": True},
        )
    else:
        # Local source: install directly from the live path.
        node = ResolvedNode(
            name=name, version=SemVer.parse(version), kind=kind,
            source=source, checksum="",
            dependencies={},
            options={"source": source, "registered-source": name},
        )

    handler = get_handler(kind)
    install_dir = project_dir
    proj_lock = install_dir / ".novium" / ".nupm-project.lock"
    with FileLock(proj_lock):
        handler.install(node, install_dir, cache)

    # Refresh the lockfile entry for this package.
    lock = Lockfile.load(install_dir)
    if lock is None:
        lock = Lockfile()
    lock.packages[f"{kind}:{name}"] = LockEntry(
        name=name, version=SemVer.parse(version), kind=kind,
        source=source, checksum=node.checksum,
        dependencies={},
        options={"source": source, "registered-source": name})
    lock.save(install_dir)

    # Keep the manifest dependency pointing at the live source.
    from .manifest import NoviumManifest
    try:
        manifest = NoviumManifest.load(install_dir)
        _apply_dependency_registered(manifest, name, version, kind, source)
        manifest.save(install_dir)
    except Exception:
        # The manifest may not exist/declare this package; that is fine — the
        # store and lockfile are still refreshed.
        pass


def sync_sources(json_out: bool = False) -> int:
    """Re-install every changed registered source into all projects that use it.

    Returns 0 when every source is in sync or was re-installed successfully,
    non-zero if any source failed to propagate.
    """
    sources = load_registrations()
    cache = PackageCache()
    rc = 0
    results: list[dict[str, Any]] = []
    dirty = False

    for name in sorted(sources):
        src = sources[name]
        try:
            current = source_checksum(src.source)
        except Exception as exc:  # pragma: no cover - network/IO
            if not json_out:
                print(f"nupm register sync: cannot checksum {src.source}: {exc}",
                      file=sys.stderr)
            results.append({"name": name, "source": src.source,
                            "status": "error", "reason": str(exc)})
            rc = 1
            continue

        changed = current != src.checksum
        if not changed:
            results.append({"name": name, "source": src.source,
                            "status": "in-sync"})
            continue

        # Source changed: re-install into every project that uses it.
        updated = 0
        for usage in list(src.used_by):
            project_dir = usage.get("project", "")
            kind = usage.get("kind", "lang")
            version = usage.get("version", DEFAULT_VERSION)
            if not project_dir:
                continue
            try:
                _reinstall_source(Path(project_dir), name, version, kind,
                                  src.source, cache)
                updated += 1
            except Exception as exc:  # pragma: no cover - per-project
                rc = 1
                if not json_out:
                    print(f"nupm register sync: failed to re-install {name} "
                          f"into {project_dir}: {exc}", file=sys.stderr)

        src.checksum = current
        src.last_synced = _now()
        sources[name] = src
        dirty = True

        results.append({
            "name": name, "source": src.source, "kind": src.kind,
            "status": "synced", "projects_updated": updated,
        })
        if not json_out:
            print(f"nupm register sync: {src.name} ({src.kind}) changed - "
                  f"re-installed into {updated} project(s).")

    if dirty:
        save_registrations(sources)

    if json_out:
        print(json.dumps({"sources": results}, indent=2, sort_keys=True))
    return rc


def _apply_dependency_registered(manifest, name: str, version: str, kind: str,
                                 source: str) -> None:
    """Record a registered-source dependency on an in-memory manifest."""
    dep = {"name": name, "version": version, "source": source,
           "registered-source": True}
    if kind == "lang":
        manifest.dependencies[name] = dep
    elif kind == "python":
        manifest.python_dependencies[name] = dep
    elif kind == "crate":
        manifest.crate_dependencies[name] = dep
    elif kind == "cabi":
        manifest.c_dependencies = [c for c in manifest.c_dependencies
                                   if c.get("name") != name]
        manifest.c_dependencies.append(dep)
    elif kind == "model":
        manifest.model_dependencies = [m for m in manifest.model_dependencies
                                       if m.get("name") != name]
        manifest.model_dependencies.append(dep)
    elif kind == "dataset":
        manifest.dataset_dependencies = [d for d in manifest.dataset_dependencies
                                         if d.get("name") != name]
        manifest.dataset_dependencies.append(dep)
    elif kind == "skill":
        manifest.skill_dependencies = [s for s in manifest.skill_dependencies
                                       if s.get("name") != name]
        manifest.skill_dependencies.append(dep)
    elif kind == "hardware":
        manifest.hardware_profiles = [h for h in manifest.hardware_profiles
                                      if h.get("name") != name]
        manifest.hardware_profiles.append(dep)
