"""Install engine for NUPM: resolve -> select artifact -> fetch -> install -> lock.

Kept separate from the argparse front-end (``nupm.cli``) and the per-command
handlers (``nupm.commands``) so the resolution/install core can be imported and
tested without pulling in the CLI.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .cache import PackageCache
from .config import config_bool, config_int, config_str, load_config
from .env import EnvironmentManager
from .handlers import get_handler
from .lockfile import LockEntry, Lockfile
from .locking import FileLock
from .manifest import DependencySpec, NoviumManifest, SemVer
from .register import (
    DEFAULT_VERSION,
    load_registrations,
    record_usage,
    save_registrations,
    source_checksum,
)
from .registry import PackageRegistry, RegistrySignatureError
from .resolver import DependencyResolver, ResolutionPlan, ResolvedNode, ResolverError
from .security import SecurityError, safe_join
from .smart import stamp_lockfile
from .suggestions import candidate_names, prompt_install_correction, suggest_corrections

#: Global advisory lock so concurrent `nupm` processes (different projects,
#: CI matrix jobs, background auto-update daemon) cannot corrupt the shared
#: cache or each other's project stores.
GLOBAL_OP_LOCK_PATH: Path | None = None


def _install_summary(started: float, count: int, project_dir: Path) -> None:
    """Print a calm, one-line timing summary (suppressed by --quiet)."""
    try:
        from .ux import note, seconds

        note(f"nupm: installed {count} package(s) in {seconds(started)} "
             f"-> {project_dir}")
    except Exception:
        pass


def _audit_install(event: str, project_dir: Path, **fields: Any) -> None:
    """Record an install event in the tamper-evident audit log (best-effort)."""
    try:
        from .guard import audit

        audit(event, project=str(project_dir), **fields)
    except Exception:
        pass


def _record_install_tools(project_dir: Path) -> None:
    """Update the software ledger after a successful install (best-effort)."""
    try:
        from .software import scan as _scan

        _scan(project_dir, tool_names=["pip", "uv", "cargo", "go", "cmake",
                                       "ninja", "gcc", "g++", "make"])
    except Exception:
        pass


def _resolve_global_op_lock_path() -> Path:
    global GLOBAL_OP_LOCK_PATH
    if GLOBAL_OP_LOCK_PATH is not None:
        return GLOBAL_OP_LOCK_PATH
    env_root = os.environ.get("NOVIUM_CACHE_DIR") or os.environ.get("NOVIUM_PKG_CACHE")
    if env_root:
        GLOBAL_OP_LOCK_PATH = Path(env_root) / ".novium-operation.lock"
    else:
        from .cache import PackageCache as _PC
        GLOBAL_OP_LOCK_PATH = _PC.default_cache_root() / ".novium-operation.lock"
    return GLOBAL_OP_LOCK_PATH


def _global_op_lock() -> FileLock | None:
    """Return a global operation lock, or None if it cannot be created."""
    try:
        return FileLock(_resolve_global_op_lock_path())
    except OSError:
        return None


def check_for_updates(
    project_dir: Path,
    registry_url: str = "",
    allow_source: bool = True,
    jobs: int = 8,
    require_signature: bool = False,
    publisher_key: str = "",
    bump: str = "minor",  # "minor" | "patch" | "major"
    dry_run: bool = False,
    json_out: bool = False,
) -> int:
    """Check every locked package for newer versions and bump them.

    For each package in the lockfile, queries the registry for the newest
    version satisfying the current constraint (or the next minor/patch/major
    bump), updates the manifest requirement, and re-resolves. Returns 0 on
    success, non-zero if any update failed.
    """
    lock = Lockfile.load(project_dir)
    if not lock or not lock.packages:
        if json_out:
            print(json.dumps({"updated": [], "skipped": [], "errors": []},
                             indent=2, sort_keys=True))
        return 0

    manifest = NoviumManifest.load(project_dir)
    cache = PackageCache()
    offline = os.environ.get("NOVIUM_OFFLINE", "").strip() in ("1", "true", "yes")
    trust_store = None
    if require_signature or publisher_key:
        from .signing import default_trust_store
        trust_store = default_trust_store()
        if publisher_key:
            trust_store.pin_key(publisher_key)
    registry = PackageRegistry(registry_url, trust_store=trust_store,
                               require_signature=require_signature)

    reg_index = {} if offline else _load_registry_index(registry)

    # Augment with cache.
    for cached in cache.list_packages():
        reg_index.setdefault(cached.name, {})[str(cached.version)] = {
            "kind": cached.kind, "source": str(cached.path),
            "checksum": cached.checksum,
            "dependencies": cached.metadata.get("dependencies", {}),
            **cached.metadata,
        }


    updated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    any_changed = False

    for _key, entry in sorted(lock.packages.items()):
        name = entry.name
        kind = entry.kind
        current_ver = entry.version

        versions = reg_index.get(name, {})
        if not versions:
            versions = reg_index.get(f"{kind}:{name}", {})
        if not versions:
            skipped.append({"kind": kind, "name": name,
                            "current": str(current_ver),
                            "reason": "not in registry"})
            continue

        # Find candidate versions newer than current.
        candidates: list[tuple[SemVer, str]] = []
        for v_str, _meta in versions.items():
            if not isinstance(v_str, str):
                continue
            try:
                v = SemVer.parse(v_str)
            except Exception:
                continue
            if v > current_ver:
                candidates.append((v, v_str))

        if not candidates:
            skipped.append({"kind": kind, "name": name,
                            "current": str(current_ver),
                            "reason": "already latest"})
            continue

        # Pick the best candidate based on bump level.
        candidates.sort(key=lambda t: t[0], reverse=True)
        best: tuple[SemVer, str] | None = candidates[0]

        if bump == "patch":
            best = max((c for c in candidates
                        if c[0].major == current_ver.major
                        and c[0].minor == current_ver.minor),
                       default=None, key=lambda t: t[0])
        elif bump == "minor":
            best = max((c for c in candidates
                        if c[0].major == current_ver.major),
                       default=None, key=lambda t: t[0])

        if best is None:
            skipped.append({"kind": kind, "name": name,
                            "current": str(current_ver),
                            "reason": f"no {bump} bump available"})
            continue

        new_ver_str = best[1]
        new_req = f"^{new_ver_str}"

        # Update the manifest requirement.
        if kind == "lang":
            manifest.dependencies[name] = new_req
        elif kind == "cabi":
            for cdep in manifest.c_dependencies:
                if cdep.get("name") == name:
                    cdep["version"] = new_req
                    break
            else:
                manifest.c_dependencies.append({"name": name, "version": new_req})
        elif kind == "model":
            for mdep in manifest.model_dependencies:
                if mdep.get("name") == name:
                    mdep["version"] = new_req
                    break
            else:
                manifest.model_dependencies.append({"name": name, "version": new_req})
        elif kind == "dataset":
            for ddep in manifest.dataset_dependencies:
                if ddep.get("name") == name:
                    ddep["version"] = new_req
                    break
            else:
                manifest.dataset_dependencies.append({"name": name, "version": new_req})
        elif kind == "python":
            manifest.python_dependencies[name] = new_req
        elif kind == "crate":
            manifest.crate_dependencies[name] = new_req
        elif kind == "skill":
            for sdep in manifest.skill_dependencies:
                if sdep.get("name") == name:
                    sdep["version"] = new_req
                    break
            else:
                manifest.skill_dependencies.append({"name": name, "version": new_req})
        elif kind == "hardware":
            for hdep in manifest.hardware_profiles:
                if hdep.get("name") == name:
                    hdep["version"] = new_req
                    break
            else:
                manifest.hardware_profiles.append({"name": name, "version": new_req})

        any_changed = True
        updated.append({
            "kind": kind, "name": name,
            "from": str(current_ver),
            "to": new_ver_str,
        })

    if not any_changed:
        if json_out:
            print(json.dumps({"updated": [], "skipped": skipped, "errors": errors},
                             indent=2, sort_keys=True))
        elif not dry_run:
            print("All dependencies are already at their newest versions.")
        return 0

    if dry_run:
        if json_out:
            print(json.dumps({"updated": updated, "skipped": skipped, "errors": errors,
                              "dryRun": True}, indent=2, sort_keys=True))
        else:
            print(f"Would update {len(updated)} package(s):")
            for u in updated:
                print(f"  [{u['kind']}] {u['name']}: {u['from']} -> {u['to']}")
        return 0

    # Save the bumped manifest, then re-resolve+install.
    if not json_out:
        print(f"Updating {len(updated)} dependency(ies)...")
    manifest.save(project_dir)

    if not offline:
        _load_registry_index(registry)

    rc = execute_install(project_dir, registry_url=registry_url,
                         allow_source=allow_source, jobs=jobs,
                         require_signature=require_signature,
                         publisher_key=publisher_key,
                         dry_run=False, json_out=json_out,
                         frozen=False, offline=offline,
                         skip_fast_path=True)

    if rc == 0:
        stamp_lockfile(project_dir)
        if json_out:
            print(json.dumps({"updated": updated, "skipped": skipped,
                              "errors": errors}, indent=2, sort_keys=True))
        elif not dry_run:  # pragma: no branch
            print(f"Successfully updated {len(updated)} package(s).")
    else:
        errors.append({"reason": f"install failed with rc={rc}"})
        if json_out:
            print(json.dumps({"updated": [], "skipped": skipped, "errors": errors},
                             indent=2, sort_keys=True))

    return rc


def _graceful() -> bool:
    """Best-effort mode: on transient failure, skip the offending unit and
    keep running so the operator isn't fully blocked until a patch ships."""
    return os.environ.get("NOVIUM_GRACEFUL", "").strip() in ("1", "true", "yes")


def hash_json(obj: Any) -> str:
    """Deterministic hash of a JSON-serializable object for cache keys."""
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]


def parse_package_spec(spec_str: str, default_kind: str = "lang") -> tuple[str, str, str]:
    """Parse string of form [kind:]name[@version], e.g. cabi:runtime@1.0.0 or math@^1.2.

    If the spec is an existing local directory path, the name is the directory
    basename and the source is the resolved path (editable/dev mode).

    Returns (name, requirement, kind). For URL specs the name is derived from
    the archive metadata after download; the requirement is the URL itself so
    the installer can fetch it.
    """
    raw = spec_str.strip()
    kind = default_kind

    is_url = raw.startswith("http://") or raw.startswith("https://") or raw.startswith("file://")
    if ":" in raw and not is_url:
        prefix, rest = raw.split(":", 1)
        if prefix in ("lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware"):
            kind = prefix
            raw = rest

    name, separator, version = raw.partition("@")
    if not name:
        raise ValueError(f"Invalid package specifier: {spec_str}")

    # For URL specs, the requirement is the full URL so the installer fetches it.
    if is_url:
        req = raw
    else:
        # Detect a local directory path (editable/dev mode).
        # When --editable is passed, a local directory becomes the package source.
        local_path = ""
        if not separator:
            candidate = Path(raw).expanduser().resolve()
            if candidate.is_dir():
                local_path = str(candidate)
                name = candidate.name
                version = "*"

        req = local_path if local_path else (version if separator else "*")
    return name, req, kind


def is_url_spec(spec_str: str) -> bool:
    """Return True when ``spec_str`` is a direct archive/package URL."""
    raw = spec_str.strip()
    return raw.startswith("http://") or raw.startswith("https://") or raw.startswith("file://")


def _extract_url_metadata(archive_path: Path) -> dict[str, Any]:
    """Read package metadata (.novium-package.json or novium.json) from an
    extracted archive directory."""
    import zipfile

    # If it's a directory (already extracted), look for metadata files directly.
    if archive_path.is_dir():
        for meta_name in (".novium-package.json", "novium.json"):
            meta_file = archive_path / meta_name
            if meta_file.is_file():
                try:
                    return json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    continue
        return {}

    # Otherwise it's an archive: read metadata from inside.
    meta = {}
    try:
        with zipfile.ZipFile(archive_path) as zf:
            for meta_name in (".novium-package.json", "novium.json"):
                try:
                    data = zf.read(meta_name)
                    meta = json.loads(data.decode("utf-8"))
                    break
                except KeyError:
                    continue
                except Exception:
                    continue
    except Exception:
        pass
    return meta


def _install_from_url(
    project_dir: Path,
    url: str,
    cache: PackageCache,
    registry: PackageRegistry,
    manifest: NoviumManifest,
    kind: str,
    allow_source: bool,
    jobs: int,
    require_signature: bool,
    publisher_key: str,
    dry_run: bool,
    json_out: bool,
) -> int:
    """Install a package directly from a URL archive.

    Downloads the archive, extracts its metadata to learn the package
    name/version/kind, then installs it into the project store like a normal
    resolved package.
    """
    import tempfile

    from .security import safe_extract_file

    if dry_run:
        if not json_out:
            print(f"[dry-run] would install from URL: {url}")
        return 0

    tmp_dir = Path(tempfile.mkdtemp(prefix="nupm-url-"))
    try:
        archive_path = tmp_dir / "package"
        try:
            archive_path = registry.download_package_to_file(
                url, archive_path, expected_sha256="", signature=None)
        except Exception as exc:
            print(f"nupm install: could not download {url}: {exc}", file=sys.stderr)
            return 1

        # Extract to read metadata.
        extract_dir = tmp_dir / "extract"
        try:
            safe_extract_file(archive_path, extract_dir)
        except Exception:
            # Not a zip or extraction failed; try treating the file itself.
            extract_dir = archive_path

        meta = _extract_url_metadata(extract_dir)
        # Prefer the original URL/archive filename over the temp download name
        # ("package"), so URL installs without metadata do not all collide.
        url_filename = Path(urllib.parse.unquote(
            urllib.parse.urlparse(url).path)).name
        pkg_name = (str(meta.get("name", "")) or
                    (url_filename.rsplit(".", 1)[0] if url_filename else "") or
                    archive_path.name.rsplit(".", 1)[0])
        pkg_ver = str(meta.get("version", "0.0.0"))
        pkg_kind = str(meta.get("kind", kind or "lang"))
        pkg_deps = meta.get("dependencies", {}) or {}
        # Never trust a checksum declared inside the downloaded archive. Compute
        # the real digest and verify the declared one against it before storing.
        from .security import hash_file

        actual_checksum = hash_file(archive_path)
        declared = str(meta.get("checksum", "")).strip().lower()
        if declared and declared != actual_checksum.lower():
            from .errors import format_error

            print(f"nupm install: checksum mismatch for {url}: "
                  f"archive declares {declared}, actual {actual_checksum}",
                  file=sys.stderr)
            print(format_error("2-04", f"{url}: declared {declared}, "
                               f"actual {actual_checksum}"), file=sys.stderr)
            return 1
        pkg_checksum = actual_checksum

        if not json_out:
            print(f"  -> Installing [{pkg_kind}] {pkg_name} @ {pkg_ver} from {url}")

        # Store in cache.
        try:
            cache.store_archive_file(
                pkg_name, pkg_ver, archive_path, kind=pkg_kind,
                metadata={"source": url, "url_installed": True,
                          "dependencies": pkg_deps},
                checksum=pkg_checksum)
        except Exception as exc:
            print(f"nupm install: could not cache {pkg_name}: {exc}", file=sys.stderr)
            return 1

        # Record the dependency in the manifest so `nupm add <url>` persists
        # the dependency. Use the URL as the requirement string so that
        # re-reading the manifest produces a valid URL spec.
        if pkg_kind == "lang":
            manifest.dependencies[pkg_name] = url
        elif pkg_kind == "python":
            manifest.python_dependencies[pkg_name] = url
        elif pkg_kind == "crate":
            manifest.crate_dependencies[pkg_name] = url
        elif pkg_kind == "cabi":
            manifest.c_dependencies = [c for c in manifest.c_dependencies
                                       if c.get("name") != pkg_name]
            manifest.c_dependencies.append({"name": pkg_name, "version": url,
                                            "source": url})
        elif pkg_kind == "model":
            manifest.model_dependencies = [m for m in manifest.model_dependencies
                                           if m.get("name") != pkg_name]
            manifest.model_dependencies.append({"name": pkg_name, "version": url,
                                                "source": url})
        elif pkg_kind == "dataset":
            manifest.dataset_dependencies = [d for d in manifest.dataset_dependencies
                                             if d.get("name") != pkg_name]
            manifest.dataset_dependencies.append({"name": pkg_name, "version": url,
                                                  "source": url})
        elif pkg_kind == "skill":
            manifest.skill_dependencies = [s for s in manifest.skill_dependencies
                                           if s.get("name") != pkg_name]
            manifest.skill_dependencies.append({"name": pkg_name, "version": url,
                                                "source": url})
        elif pkg_kind == "hardware":
            manifest.hardware_profiles = [h for h in manifest.hardware_profiles
                                          if h.get("name") != pkg_name]
            manifest.hardware_profiles.append({"name": pkg_name, "version": url,
                                               "source": url})

        # Install via handler.
        handler = get_handler(pkg_kind)
        node = ResolvedNode(
            name=pkg_name, version=SemVer.parse(pkg_ver), kind=pkg_kind,
            source=url, checksum=pkg_checksum,
            dependencies=pkg_deps, options={"source": url, "url_installed": True})
        proj_lock = project_dir / ".novium" / ".nupm-project.lock"
        with FileLock(proj_lock):
            handler.install(node, project_dir, cache)

        # Record in lockfile so `nupm reinstall` can find it.
        lock = Lockfile()
        lock.packages[f"{pkg_kind}:{pkg_name}"] = LockEntry(
            name=pkg_name, version=SemVer.parse(pkg_ver), kind=pkg_kind,
            source=url, checksum=pkg_checksum,
            dependencies=pkg_deps,
            options={"source": url, "url_installed": True})
        lock.save(project_dir)
        stamp_lockfile(project_dir)

        # Persist the manifest with the new dependency.
        try:
            manifest.save(project_dir)
        except Exception as exc:
            if _graceful():
                print(f"warning: degraded: manifest write failed: {exc}",
                      file=sys.stderr)
            else:
                raise

        print(f"  [ok] Installed [{pkg_kind}] {pkg_name} @ {pkg_ver} from {url}")
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _apply_dependency(manifest: NoviumManifest, name: str, req: str, kind: str,
                      source: str = "", editable: bool = False) -> None:
    """Record a dependency on an in-memory manifest (no disk write).

    Kept pure so ``nupm add`` can plan/install first and only *commit* the
    manifest once the dependency actually resolves and installs.
    """
    dep: dict[str, Any] = {"name": name, "version": req}
    if source:
        dep["source"] = source
    if editable:
        dep["editable"] = True

    if kind == "lang":
        manifest.dependencies[name] = dep if (source or editable) else req
    elif kind == "cabi":
        manifest.c_dependencies = [c for c in manifest.c_dependencies if c.get("name") != name]
        manifest.c_dependencies.append(dep)
    elif kind == "model":
        manifest.model_dependencies = [m for m in manifest.model_dependencies if m.get("name") != name]
        manifest.model_dependencies.append(dep)
    elif kind == "dataset":
        manifest.dataset_dependencies = [d for d in manifest.dataset_dependencies if d.get("name") != name]
        manifest.dataset_dependencies.append(dep)
    elif kind == "python":
        manifest.python_dependencies[name] = dep if (source or editable) else req
    elif kind == "crate":
        manifest.crate_dependencies[name] = dep if (source or editable) else req
    elif kind == "skill":
        manifest.skill_dependencies = [s for s in manifest.skill_dependencies if s.get("name") != name]
        manifest.skill_dependencies.append(dep)
    elif kind == "hardware":
        manifest.hardware_profiles = [h for h in manifest.hardware_profiles if h.get("name") != name]
        manifest.hardware_profiles.append(dep)


def _load_registry_index(registry: PackageRegistry) -> dict[str, Any]:
    """Load a registry index, warning loudly (not silently) on failure.

    An unreachable/typo'd registry must not masquerade as "package not found";
    we surface the error and fall back to the local cache only. Signature and
    trust failures are *always* fatal and are never degraded away.
    """
    try:
        result = registry.load_index().get("packages", {})
        return result
    except RegistrySignatureError:
        raise
    except Exception as exc:
        if registry.url:
            print(f"warning: registry {registry.url!r} unavailable: {exc}", file=sys.stderr)
        return {}


#: Extracts the plain package name from a solver "not found" message, e.g.
#: "Package 'lang:maths' not found ..." or "Package 'maths' not found ...".
_NOT_FOUND_RE = re.compile(r"Package '(?:[^']*:)?([^']+)' not found", re.IGNORECASE)


def _extract_missing_name(error_message: str) -> str | None:
    """Return the plain package name a resolver ``not found`` error is about."""
    match = _NOT_FOUND_RE.search(error_message or "")
    return match.group(1) if match else None


def _revert_dependency(manifest: NoviumManifest, name: str, kind: str) -> None:
    """Undo ``_apply_dependency`` for ``name``/``kind`` on an in-memory manifest.

    Used when auto-correcting a mistyped package spec so the wrong name never
    gets committed to novium.json.
    """
    if kind == "lang":
        manifest.dependencies.pop(name, None)
    elif kind == "python":
        manifest.python_dependencies.pop(name, None)
    elif kind == "crate":
        manifest.crate_dependencies.pop(name, None)
    elif kind == "cabi":
        manifest.c_dependencies = [c for c in manifest.c_dependencies if c.get("name") != name]
    elif kind == "model":
        manifest.model_dependencies = [m for m in manifest.model_dependencies if m.get("name") != name]
    elif kind == "dataset":
        manifest.dataset_dependencies = [d for d in manifest.dataset_dependencies if d.get("name") != name]
    elif kind == "skill":
        manifest.skill_dependencies = [s for s in manifest.skill_dependencies if s.get("name") != name]
    elif kind == "hardware":
        manifest.hardware_profiles = [h for h in manifest.hardware_profiles if h.get("name") != name]


def _refresh_registered_sources(
    manifest: NoviumManifest, cache: PackageCache, project_dir: Path,
) -> list[str]:
    """Evict cached copies of registered sources whose content changed since
    registration, so the next resolution reinstalls them from the live source.

    This is what makes an edit to a registered local file (or a new cloud
    artifact) propagate to a project on the next ``nupm install``. Returns the
    names of sources that changed (and were evicted).
    """
    sources = load_registrations()
    if not sources:
        return []
    # Index registered sources by their live source path so manifest entries
    # (which record source = path/URL) can be matched back to a registration.
    by_path = {s.source: s for s in sources.values()}
    lock = Lockfile.load(project_dir)
    changed: list[str] = []
    dirty = False
    for spec in manifest.all_dependencies():
        src_entry = by_path.get(spec.source) if spec.source else None
        if src_entry is None:
            continue
        try:
            current = source_checksum(spec.source)
        except Exception:
            # A transiently-unreachable cloud source must not block an install.
            continue
        if current == src_entry.checksum:
            continue
        key = f"{spec.kind}:{spec.name}"
        version = DEFAULT_VERSION
        if lock and key in lock.packages:
            version = str(lock.packages[key].version)
        shutil.rmtree(cache.package_path(spec.name, version, spec.kind),
                      ignore_errors=True)
        src_entry.checksum = current
        dirty = True
        changed.append(src_entry.name)
    if dirty:
        save_registrations(sources)
    return changed


def _print_not_found_suggestion(message: str, reg_index: dict[str, Any],
                                package_spec: str | None) -> None:
    """Pretty-print a resolver ``not found`` failure plus correction hints."""
    print(message, file=sys.stderr)
    missing = _extract_missing_name(message)
    if missing:
        suggestions = suggest_corrections(missing, candidate_names(reg_index))
        if suggestions:
            best = suggestions[0]
            print(f"Did you mean '{best}'?", file=sys.stderr)
            print(f"Do you wanna install this with the command: nupm install {best}",
                  file=sys.stderr)
            print(f"Or add it as a dependency: nupm add {best}", file=sys.stderr)
        elif package_spec:
            print(f"No close match for '{missing}' in the registry or local cache.",
                  file=sys.stderr)
            print("Check the spelling, or run `nupm search <name>` to find it.",
                  file=sys.stderr)


def _detect_shell() -> str:
    """Detect the user's shell from environment variables."""
    shell = os.environ.get("SHELL", "")
    comspec = os.environ.get("COMSPEC", "")
    if comspec:
        comspec_lower = comspec.lower()
        if "powershell" in comspec_lower:
            return "powershell"
        if "cmd.exe" in comspec_lower:
            return "cmd"
    if shell:
        base = Path(shell).name.lower()
        if base in ("pwsh", "powershell.exe"):
            return "powershell"
        if base in ("bash", "zsh", "sh", "dash", "fish"):
            return base
    if sys.platform == "win32":
        return "cmd"
    return "sh"


def _materialize_environment(project_dir: Path, json_out: bool = False) -> None:
    """Create the isolated environment so installed software is on PATH.

    Materializes ``.novium/env`` (activation scripts that prepend every
    installed package's bin directory onto PATH). Never fails the install:
    problems are surfaced as a warning only.
    """
    mgr = EnvironmentManager(project_dir)
    descriptor, _ = mgr.create(venv=False, dry_run=False)
    path_dirs = list((descriptor.to_dict().get("prepend") or {}).get("PATH") or [])
    if json_out:
        return
    if path_dirs:
        print("Installed software is available on PATH (.novium/env):")
        for d in path_dirs:
            print(f"  {d}")
    shell = _detect_shell()
    print("Activate the environment to use it on PATH:")
    if shell == "powershell":
        print(f"  PowerShell:  . {mgr.env_dir / 'activate.ps1'}   (detected shell)")
        print(f"  bash:        . {mgr.env_dir / 'activate.sh'}")
        print(f"  cmd.exe:     {mgr.env_dir / 'activate.cmd'}")
    elif shell == "cmd":
        print(f"  cmd.exe:     {mgr.env_dir / 'activate.cmd'}   (detected shell)")
        print(f"  PowerShell:  . {mgr.env_dir / 'activate.ps1'}")
        print(f"  bash:        . {mgr.env_dir / 'activate.sh'}")
    else:
        print(f"  {shell}:       . {mgr.env_dir / 'activate.sh'}   (detected shell)")
        print(f"  PowerShell:  . {mgr.env_dir / 'activate.ps1'}")
        print(f"  cmd.exe:     {mgr.env_dir / 'activate.cmd'}")


def _nodes_from_lock(lock: Lockfile) -> list[ResolvedNode]:
    """Rebuild the install plan straight from a lockfile, in dependency order.

    Used by ``--frozen`` so an install performs no re-resolution: the lockfile
    is the single source of truth for versions, sources and checksums.
    """
    nodes: dict[str, ResolvedNode] = {}
    by_ref: dict[str, str] = {}
    for entry in lock.packages.values():
        node = ResolvedNode(
            name=entry.name,
            version=entry.version,
            kind=entry.kind,
            source=entry.source or "",
            checksum=entry.checksum or "",
            dependencies=dict(entry.dependencies or {}),
            options=dict(entry.options or {}),
        )
        nodes[node.key] = node
        by_ref[node.key] = node.key
        by_ref.setdefault(node.name, node.key)

    order: list[ResolvedNode] = []
    done: set[str] = set()

    def visit(key: str, stack: set[str]) -> None:
        if key in done or key in stack or key not in nodes:
            return
        stack.add(key)
        for dep in sorted(nodes[key].dependencies):
            visit(by_ref.get(dep, dep), stack)
        stack.discard(key)
        done.add(key)
        order.append(nodes[key])

    for key in sorted(nodes):
        visit(key, set())
    return order


def _frozen_problems(project_dir: Path, manifest: NoviumManifest,
                     lock: Lockfile) -> list[str]:
    """Report why a lockfile is unsafe to install verbatim under ``--frozen``."""
    from .smart import manifest_fingerprint

    problems: list[str] = []
    # A frozen install must not accept a pin without a usable checksum.
    problems.extend(lock.verify_checksums())
    raw = project_dir / "novium.lock.json"
    locked_fp = ""
    if raw.is_file():
        try:
            locked_fp = str(json.loads(raw.read_text(encoding="utf-8"))
                            .get("manifestFingerprint", ""))
        except Exception:
            locked_fp = ""
    if locked_fp and locked_fp != manifest_fingerprint(project_dir):
        problems.append("manifest changed since the lockfile was written")
    locked_names = set(lock.packages.keys())
    for spec in manifest.all_dependencies():
        spec_key = f"{spec.kind}:{spec.name}"
        if spec_key not in locked_names and spec.name not in locked_names:
            problems.append(f"'{spec_key}' is declared but absent from the lockfile")
    problems.extend(lock.verify_content_hash())
    return problems


def _frozen_plan(project_dir: Path, manifest: NoviumManifest,
                 json_out: bool) -> ResolutionPlan | None:
    """Build the plan verbatim from the lockfile, or ``None`` if it is unsafe."""
    lock = Lockfile.load(project_dir)
    if lock is None or not lock.packages:
        print("nupm install: --frozen requires a populated lockfile "
              "(run `nupm i` first)", file=sys.stderr)
        return None
    problems = _frozen_problems(project_dir, manifest, lock)
    if problems:
        for problem in problems:
            print(f"nupm install: lockfile out of date: {problem}", file=sys.stderr)
        print("nupm install: refusing --frozen install; run `nupm i` to refresh "
              "the lockfile.", file=sys.stderr)
        return None
    nodes = _nodes_from_lock(lock)
    if not json_out:
        print(f"Frozen install: {len(nodes)} locked package(s).")
    return ResolutionPlan(
        nodes=nodes,
        chosen={n.name: n.version for n in nodes},
        chosen_by_key={n.key: n.version for n in nodes},
    )


def _node_artifact(node: ResolvedNode, allow_source: bool,
                   target: str = "") -> dict[str, Any]:
    """Pick the host-compatible artifact for a resolved node (Pillar 4).

    Registry entries may advertise an ``artifacts`` list (platform wheels,
    universal binaries, sdists). When present we select the best match for this
    host; otherwise we fall back to the entry's declared ``source``.

    ``target`` (e.g. ``novium_n1``) restricts selection to artifacts declaring
    that target, falling back to target-agnostic artifacts when none match.
    """
    from .platform_tag import select_artifact

    arts = node.options.get("artifacts")
    if isinstance(arts, list) and arts:
        if target:
            wanted = target.strip().lower()
            specific = [a for a in arts if isinstance(a, dict)
                        and str(a.get("target", "")).strip().lower() == wanted]
            universal = [a for a in arts if isinstance(a, dict)
                         and not str(a.get("target", "")).strip()]
            arts = specific or universal
        match = select_artifact(arts, allow_source=allow_source)
        if match is not None:
            art = match.artifact
            return {
                "url": str(art.get("url", node.source)),
                "sha256": str(art.get("sha256", node.checksum)),
                "signature": art.get("signature") or node.options.get("signature"),
                "source": match.source,
                "reason": match.reason,
            }
        return {"url": "", "sha256": "", "signature": None, "source": False,
                "reason": "no compatible artifact for host"}
    return {"url": node.source, "sha256": node.checksum,
            "signature": node.options.get("signature"), "source": False,
            "reason": "declared source"}


def _download_with_retry(registry: PackageRegistry, url: str, dest: Path,
                         expected_sha256: str = "", signature: Any = None,
                         retries: int = 3, delay: float = 0.25,
                         progress: Any = None) -> Path:
    """Download a package archive, retrying transient failures a few times.

    "ps acting up" (a flaky network/registry) should not abort an install of a
    package whose name is correct: try again a bounded number of times before
    giving up.
    """
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return registry.download_package_to_file(
                url, dest, expected_sha256=expected_sha256, signature=signature,
                progress=progress)
        except Exception as exc:
            # Security failures are deterministic: retrying them only obscures
            # the real reason and wastes time.
            if isinstance(exc, (RegistrySignatureError, SecurityError)):
                raise
            last_exc = exc
            if attempt < retries:
                print(f"    download failed ({exc}); retry {attempt}/{retries} "
                      f"in {delay * attempt:.0f}s ...")
                time.sleep(delay * attempt)
    assert last_exc is not None
    raise last_exc


def _install_from_source(node: ResolvedNode, cache: PackageCache,
                         registry: PackageRegistry, url: str,
                         expected_sha256: str = "", signature: Any = None) -> bool:
    """Download an sdist for ``node`` and build it with the local toolchain.

    Streams the archive to disk before extracting — never buffers the whole
    sdist in memory, so large source distributions don't OOM the installer.
    """

    from .builders import ProjectBuilder
    from .security import safe_extract_file

    if not url:
        return False
    tmp_src = Path(tempfile.mkdtemp(prefix="nupm-src-"))
    try:
        archive_path = tmp_src / "source"
        try:
            archive_path = _download_with_retry(
                registry, url, archive_path,
                expected_sha256=expected_sha256, signature=signature)
        except Exception as exc:
            print(f"  warning: could not fetch source for {node.name} after retries: {exc}")
            return False

        tmp = Path(tempfile.mkdtemp(prefix="nupm-src-extract-"))
        try:
            safe_extract_file(archive_path, tmp)
            entries = list(tmp.iterdir())
            root = entries[0] if len(entries) == 1 and entries[0].is_dir() else tmp
            res = ProjectBuilder.build(root, profile="release")
            if not res.success:
                print(f"  warning: source build failed for {node.name} "
                      f"[{res.system}] rc={res.returncode}")
                print((res.output or "")[-1500:])
                return False
            cache.store_directory(node.name, node.version, root, kind=node.kind,
                                  metadata={"source_built": True,
                                            "built_with": res.system})
            print(f"  built {node.name}@{node.version} from source [{res.system}]")
            return True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        shutil.rmtree(tmp_src, ignore_errors=True)


def _plan_payload(plan: Any, artifacts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Serializable view of a resolution plan (for --dry-run/--json)."""
    out: list[dict[str, Any]] = []
    for node in plan.nodes:
        info = artifacts[node.key]
        out.append({
            "name": str(node.name),
            "version": str(node.version),
            "kind": str(node.kind),
            "source": info.get("url") or node.source or "",
            "sha256": info.get("sha256") or node.checksum or "",
            "reason": info.get("reason", ""),
            "dependencies": {str(k): str(v) for k, v in (node.dependencies or {}).items()},
        })
    return out


def execute_install(
    project_dir: Path,
    registry_url: str | None = None,
    package_spec: str | None = None,
    allow_source: bool | None = None,
    jobs: int | None = None,
    require_signature: bool | None = None,
    publisher_key: str | None = None,
    dry_run: bool | None = None,
    json_out: bool | None = None,
    frozen: bool | None = None,
    offline: bool | None = None,
    editable: bool | None = False,
    auto_install: bool = False,
    interactive: bool = False,
    missing_only: bool = False,
    install_to: str = "",
    reinstall: bool = False,
    skip_fast_path: bool = False,
    target: str = "",
) -> int:
    _audit_install("install.start", project_dir, registry=registry_url or "")
    # Acquire the global operation lock so concurrent `nupm` processes
    # (different projects, CI matrix jobs, background auto-update) cannot
    # corrupt the shared cache or each other's project stores.
    op_lock = _global_op_lock()
    lock_acquired = False
    if op_lock is not None:
        try:
            op_lock.acquire()
            lock_acquired = True
        except TimeoutError:
            print("nupm: another nupm operation is in progress; waiting...",
                  file=sys.stderr)
            try:
                op_lock.acquire()
                lock_acquired = True
            except TimeoutError:
                print("nupm: could not acquire operation lock; try again later.",
                      file=sys.stderr)
                return 1

    try:
        return _execute_install_inner(
            project_dir, registry_url, package_spec, allow_source, jobs,
            require_signature, publisher_key, dry_run, json_out,
            frozen, offline, editable, auto_install, interactive,
            missing_only, install_to, reinstall, skip_fast_path, target,
        )
    finally:
        if lock_acquired and op_lock is not None:
            op_lock.release()


def _execute_install_inner(
    project_dir: Path,
    registry_url: str | None = None,
    package_spec: str | None = None,
    allow_source: bool | None = None,
    jobs: int | None = None,
    require_signature: bool | None = None,
    publisher_key: str | None = None,
    dry_run: bool | None = None,
    json_out: bool | None = None,
    frozen: bool | None = None,
    offline: bool | None = None,
    editable: bool | None = False,
    auto_install: bool = False,
    interactive: bool = False,
    missing_only: bool = False,
    install_to: str = "",
    reinstall: bool = False,
    skip_fast_path: bool = False,
    target: str = "",
) -> int:
    started = time.monotonic()
    cfg = load_config()
    registry_url = config_str(cfg, "registry", "NOVIUM_REGISTRY", registry_url, "")
    allow_source = config_bool(cfg, "allow_source", "NOVIUM_ALLOW_SOURCE",
                               allow_source, True)
    jobs = config_int(cfg, "jobs", "NOVIUM_JOBS", jobs, 8)
    require_signature = config_bool(cfg, "require_signature",
                                    "NOVIUM_REQUIRE_SIGNATURE",
                                    require_signature, False)
    publisher_key = config_str(cfg, "publisher_key",
                               "NOVIUM_PUBLISHER_KEY", publisher_key, "")
    target = config_str(cfg, "target", "NOVIUM_TARGET", target, "")
    dry_run = config_bool(cfg, "dry_run", "NOVIUM_DRY_RUN", dry_run, False)
    json_out = config_bool(cfg, "json_out", "NOVIUM_JSON", json_out, False)
    frozen = config_bool(cfg, "frozen", "NOVIUM_FROZEN", frozen, False)
    offline = config_bool(cfg, "offline", "NOVIUM_OFFLINE", offline, False)
    editable = config_bool(cfg, "editable", "NOVIUM_EDITABLE", editable, False)
    interactive = config_bool(cfg, "interactive", "NOVIUM_INTERACTIVE", interactive, False)
    missing_only = config_bool(cfg, "missing_only", "NOVIUM_MISSING_ONLY", missing_only, False)
    install_to = config_str(cfg, "install_to", "NOVIUM_INSTALL_TO", install_to, "")
    reinstall = config_bool(cfg, "reinstall", "NOVIUM_REINSTALL", reinstall, False)

    manifest = NoviumManifest.load(project_dir)
    cache = PackageCache()
    offline = offline or os.environ.get("NOVIUM_OFFLINE", "").strip() in ("1", "true", "yes")
    frozen = frozen or os.environ.get("NOVIUM_FROZEN", "").strip() in ("1", "true", "yes")

    # Auto-propagate changes from registered sources (--register-local /
    # --register-cloud): evict cached copies whose content changed since
    # registration so the next resolution reinstalls them from the live source.
    refreshed = _refresh_registered_sources(manifest, cache, project_dir)
    if refreshed and not json_out:
        print(f"nupm install: registered source(s) changed: {', '.join(refreshed)} "
              f"- reinstalling from the live source.")

    trust_store = None
    if publisher_key or require_signature:
        from .signing import default_trust_store
        trust_store = default_trust_store()
        if publisher_key:
            trust_store.pin_key(publisher_key)
    registry = PackageRegistry(registry_url, trust_store=trust_store,
                               require_signature=require_signature)

    # Reinstall: evict locked packages from the cache so they are re-downloaded
    # and re-built instead of reused from cache.
    if reinstall and not package_spec:
        lock_for_reinstall = Lockfile.load(project_dir)
        if lock_for_reinstall and lock_for_reinstall.packages:
            for _name, entry in lock_for_reinstall.packages.items():
                try:
                    cache_dir = cache.package_path(
                        entry.name, entry.version, entry.kind)
                    if cache_dir.is_dir():
                        shutil.rmtree(cache_dir, ignore_errors=True)
                        if not json_out:
                            print(f"  evicted {entry.name}@{entry.version} from cache")
                except Exception:
                    pass  # non-fatal: install will still try

    spec_applied = False
    applied_name: str | None = None
    applied_kind: str = "lang"
    reg_used = False
    if package_spec:
        name, req, kind = parse_package_spec(package_spec)

        # If the spec names a registered source (--register-local /
        # --register-cloud), install from its live source instead of the
        # registry. The resolver synthesizes a pinned candidate from the
        # declared source, and the handler copies from that live location.
        registered_source = ""
        reg_name = ""
        # Registrations are keyed by bare name; a kind-qualified or pinned spec
        # (e.g. cabi:myreg@1.0.0) must be normalized before lookup/record_usage.
        reg_lookup = (package_spec if is_url_spec(package_spec) else
                      package_spec.split(":", 1)[-1].split("@", 1)[0])
        try:
            _src_entry = load_registrations().get(reg_lookup)
        except Exception:
            _src_entry = None
        reg_used = False
        if _src_entry is not None:
            registered_source = _src_entry.source
            reg_name = reg_lookup
            reg_used = True

        # URL spec: install directly from an archive URL, bypassing resolution.
        if is_url_spec(package_spec):
            return _install_from_url(
                project_dir, package_spec, cache, registry, manifest, kind,
                allow_source, jobs, require_signature, publisher_key,
                dry_run, json_out)

        # Reinstall a single spec: evict it from cache first so it is
        # re-downloaded rather than reused.
        if reinstall:
            try:
                pkg_dir = cache.package_path(name, req or "*", kind)
                if pkg_dir.is_dir():
                    shutil.rmtree(pkg_dir, ignore_errors=True)
                    if not json_out:
                        print(f"  evicted {name} from cache for reinstall")
            except Exception:
                pass

        if editable and req and Path(req).is_dir():
            # Editable/dev mode: symlink a local path into the project store,
            # skip resolution, record directly in the lockfile.
            _apply_dependency(manifest, name, "*", kind, source=req, editable=True)
            spec_applied = True

            version = "0.0.0"
            dest = safe_join(project_dir, ".novium", "packages", name, version)
            src = Path(req)

            proj_lock = project_dir / ".novium" / ".nupm-project.lock"
            with FileLock(proj_lock):
                if dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                try:
                    os.symlink(src, dest, target_is_directory=True)
                    method = "symlink"
                except OSError:
                    shutil.copytree(src, dest, symlinks=True)
                    method = "copy"

                # Write package metadata.
                meta_path = dest / ".novium-package.json"
                meta = {
                    "name": name,
                    "version": version,
                    "kind": kind,
                    "source": req,
                    "editable": True,
                    "checksum": "editable-local",
                }
                meta_path.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")

            # Run the handler's post_install for the editable package.
            try:
                handler = get_handler(kind)
                node = ResolvedNode(
                    name=name, version=SemVer.parse(version), kind=kind,
                    source=req, checksum="editable-local",
                    dependencies={}, options={"source": req, "editable": True})
                handler.post_install(project_dir, [node])
            except Exception as exc:
                if _graceful():
                    print(f"warning: degraded: post_install for {kind}: {exc}",
                          file=sys.stderr)
                else:
                    raise

            # Record in lockfile.
            lock = Lockfile()
            lock.packages[f"{kind}:{name}"] = LockEntry(
                name=name, version=SemVer.parse(version), kind=kind,
                source=req, checksum="editable-local",
                dependencies={}, options={"source": req, "editable": True})
            if spec_applied:  # pragma: no branch
                manifest.save(project_dir)
            lock.save(project_dir)
            stamp_lockfile(project_dir)
            print(f"Successfully added editable package [{kind}] {name} from {req} "
                  f"({method}).")
            return 0
        else:
            _apply_dependency(manifest, name, req, kind,
                              source=registered_source)
            spec_applied = True
            applied_name = name
            applied_kind = kind

    all_specs = manifest.all_dependencies()
    if missing_only:
        # Only keep specs whose package is not already in the local cache.
        missing_specs: list[DependencySpec] = []
        for spec in all_specs:
            # cache.has() needs a real version; check each version bucket instead.
            found = False
            for cached_pkg in cache.list_packages(kind=spec.kind or "lang"):
                if cached_pkg.name == spec.name:
                    found = True
                    break
            if not found:
                missing_specs.append(spec)
        skipped = len(all_specs) - len(missing_specs)
        all_specs = missing_specs
        if not json_out and skipped:
            print(f"Skipping {skipped} already-cached package(s) (--missing-only).")

    # URL specs: install directly from archive URLs, bypassing resolution.
    url_specs = [s for s in all_specs if is_url_spec(s.requirement)]
    all_specs = [s for s in all_specs if not is_url_spec(s.requirement)]
    url_installed = False
    for spec in url_specs:
        rc = _install_from_url(
            project_dir, spec.requirement, cache, registry, manifest,
            spec.kind or "lang", allow_source, jobs, require_signature,
            publisher_key, dry_run, json_out)
        if rc != 0:
            return rc
        url_installed = True
        spec_applied = True
    if not all_specs:
        if url_installed and not json_out:
            print(f"Installed {len(url_specs)} package(s) from URL(s).")
        if spec_applied:
            with contextlib.suppress(Exception):
                manifest.save(project_dir)
        # Only save an empty lockfile when no URL packages were installed
        # (they already saved their own lockfile in _install_from_url).
        if not url_installed:
            with contextlib.suppress(Exception):
                Lockfile().save(project_dir)
        with contextlib.suppress(Exception):
            stamp_lockfile(project_dir)
        if not dry_run:
            with contextlib.suppress(Exception):
                _materialize_environment(project_dir, json_out=json_out)
        final_lock = Lockfile.load(project_dir)
        installed = len(final_lock.packages) if final_lock else 0
        if json_out:
            print(json.dumps({"dryRun": dry_run, "installed": installed,
                              "packages": []}, indent=2, sort_keys=True))
            return 0
        print(f"Successfully installed and locked {installed} package(s).")
        _install_summary(started, installed, project_dir)
        _record_install_tools(project_dir)
        _audit_install("install.ok", project_dir, packages=installed)
        return 0

    # Fast path: lockfile is current (contentHash matches manifest fingerprint)
    # and every locked package is already in the cache -> skip resolution entirely.
    if (not skip_fast_path and not package_spec and not dry_run
            and not frozen and not offline and not reinstall):
        lock_candidate = Lockfile.load(project_dir)
        if lock_candidate and lock_candidate.packages:
            from .smart import manifest_fingerprint
            # contentHash is over pins only; fingerprint covers manifest.
            # If both match and all packages are cached, we're done.
            try:
                raw = json.loads((project_dir / "novium.lock.json").read_text(encoding="utf-8"))
                locked_fp = str(raw.get("manifestFingerprint", ""))
                if locked_fp and locked_fp == manifest_fingerprint(project_dir):
                    all_cached = all(
                        cache.has(e.name, e.version, e.kind)
                        for e in lock_candidate.packages.values()
                    )
                    if all_cached:
                        if not json_out:
                            print("Lockfile current and all packages cached - skipping resolution.")
                        stamp_lockfile(project_dir)
                        # Keep the PATH environment current even on cache hits.
                        if not dry_run:  # pragma: no branch
                            try:
                                _materialize_environment(project_dir, json_out=json_out)
                            except Exception as exc:  # pragma: no cover - defensive
                                print(f"warning: could not materialize environment: {exc}",
                                      file=sys.stderr)
                        print(f"Successfully installed and locked {len(lock_candidate.packages)} package(s).")
                        _install_summary(started, len(lock_candidate.packages), project_dir)
                        return 0
            except Exception:
                pass  # fall through to normal resolution

    if not json_out:
        print(f"Resolving {len(all_specs)} dependency requirement(s)...")

    reg_index: dict[str, Any] = {}
    if frozen:
        plan = _frozen_plan(project_dir, manifest, json_out)
        if plan is None:
            return 1
    else:
        # Fetch available packages from registry (skipped entirely when offline).
        reg_index = {} if offline else _load_registry_index(registry)
        # Fingerprint the registry *before* cache augmentation: the local cache
        # grows with every install, so hashing it would invalidate the plan cache
        # on each subsequent run.
        registry_hash = hash_json(reg_index)

        # Workspace members resolve to each other locally (like npm/cargo
        # workspaces): inject them as pinned, path-backed registry candidates.
        try:
            from .workspace import WorkspaceManager

            ws = WorkspaceManager(project_dir)
            for member in ws.members.values():
                member_manifest = member.manifest
                if member_manifest is None:
                    continue
                name = str(getattr(member_manifest, "name", "") or member.key)
                version = str(getattr(member_manifest, "version", "0.0.0") or "0.0.0")
                kind = str(getattr(member_manifest, "kind", "lang") or "lang")
                local_entry = {
                    "name": name, "version": version, "kind": kind,
                    "source": str(member.path), "checksum": "workspace-local",
                    "dependencies": dict(getattr(member_manifest, "dependencies", {}) or {}),
                    "workspace": True,
                }
                reg_index.setdefault(name, {})[version] = local_entry
                reg_index.setdefault(f"{kind}:{name}", {})[version] = dict(local_entry)
        except Exception:
            pass  # workspace linking is best-effort

        # Augment registry index with packages currently in local cache
        for cached_pkg in cache.list_packages():
            reg_index.setdefault(cached_pkg.name, {})[str(cached_pkg.version)] = {
                "kind": cached_pkg.kind,
                "source": str(cached_pkg.path),
                "checksum": cached_pkg.checksum,
                "dependencies": cached_pkg.metadata.get("dependencies", {}),
                **cached_pkg.metadata,
            }
            # Kind-aware bucket too, so lang:foo vs cabi:foo stay distinct.
            reg_index.setdefault(f"{cached_pkg.kind}:{cached_pkg.name}", {})[str(cached_pkg.version)] = {
                "kind": cached_pkg.kind,
                "source": str(cached_pkg.path),
                "checksum": cached_pkg.checksum,
                "dependencies": cached_pkg.metadata.get("dependencies", {}),
                **cached_pkg.metadata,
            }

        resolver = DependencyResolver()

        # Resolution cache: skip re-resolution when the manifest fingerprint
        # and registry content haven't changed since the last successful resolve.
        from .smart import manifest_fingerprint

        # Use a filesystem-safe separator: ':' would create an NTFS alternate
        # data stream on Windows instead of a normal cache file.
        cache_key = f"{manifest_fingerprint(project_dir)}_{registry_hash}"
        resolution_cache_dir = (
            project_dir / ".novium" / "resolution-cache"
        )
        cached_plan_path = resolution_cache_dir / f"{cache_key}.json"
        use_cached = False
        if not dry_run and not frozen and cached_plan_path.is_file():
            try:
                cached_data = json.loads(cached_plan_path.read_text(encoding="utf-8"))
                # Rebuild plan nodes from cached data.
                cached_nodes = []
                for nd in cached_data.get("nodes", []):
                    cached_nodes.append(ResolvedNode(
                        name=nd["name"],
                        version=SemVer.parse(nd["version"]),
                        kind=nd["kind"],
                        source=nd.get("source", ""),
                        checksum=nd.get("checksum", ""),
                        dependencies=nd.get("dependencies", {}),
                        options=nd.get("options", {}),
                    ))
                # Re-validate each cached node against the freshly loaded index:
                # a tampered .novium/resolution-cache file must not be able to
                # inject arbitrary download URLs or checksums.
                for node in cached_nodes:
                    cached_entry: dict[str, Any] = {}
                    for bucket in (node.name, f"{node.kind}:{node.name}"):
                        versions = reg_index.get(bucket) or {}
                        if isinstance(versions, dict):
                            cached_entry = cached_entry or (versions.get(str(node.version)) or {})
                    if not cached_entry:
                        raise ValueError(f"cached plan references unknown package {node.name}")
                    if (str(cached_entry.get("source", "")) != node.source
                            or str(cached_entry.get("checksum", "")) != node.checksum):
                        raise ValueError("cached plan does not match registry metadata")
                plan = ResolutionPlan(
                    nodes=cached_nodes,
                    chosen={n.name: n.version for n in cached_nodes},
                    chosen_by_key={n.key: n.version for n in cached_nodes},
                )
                use_cached = True
            except Exception:
                use_cached = False

        if not use_cached:
            # Resolution with one auto-correction retry: when the user
            # mistypes a package spec (`nupm add maths`), suggest the closest
            # match and offer to install it with `nupm install <name>` /
            # `nupm add <name>`; with --yes (or a TTY confirmation) retry the
            # install under the corrected name automatically.
            tried_correction = False
            while True:
                try:
                    plan = resolver.resolve(all_specs, available_packages=reg_index)
                except ResolverError as exc:
                    message = str(exc)
                    # Only mistypings get the suggestion treatment; version
                    # conflicts and unsatisfiable constraints propagate as
                    # before so callers/tests see the original error.
                    if "not found" not in message.lower():
                        raise
                    if (not tried_correction and spec_applied):
                        missing_key = _extract_missing_name(message)
                        if missing_key:
                            missing_name, _req, _kind = parse_package_spec(
                                missing_key)
                            suggestions = suggest_corrections(
                                missing_name, candidate_names(reg_index))
                            chosen = prompt_install_correction(
                                missing_name, suggestions,
                                auto_install=bool(auto_install))
                            if chosen:
                                # Drop the mistyped spec from the in-memory
                                # manifest so only the fix gets committed.
                                if applied_name:
                                    _revert_dependency(manifest, applied_name,
                                                       applied_kind)
                                    spec_applied = False
                                chosen_kind = _kind or "lang"
                                _apply_dependency(manifest, chosen, "*",
                                                  chosen_kind)
                                spec_applied = True
                                applied_name = chosen
                                applied_kind = chosen_kind
                                # URL specs were already installed above;
                                # re-resolving them as version constraints
                                # would fail, so filter them back out.
                                all_specs = [
                                    s for s in manifest.all_dependencies()
                                    if not is_url_spec(s.requirement)]
                                tried_correction = True
                                continue
                    _print_not_found_suggestion(message, reg_index,
                                                package_spec)
                    from .errors import format_error

                    print(format_error("2-02", message), file=sys.stderr)
                    return 1
                break

            # Cache the resolution result for next time.
            if not dry_run:
                try:
                    resolution_cache_dir.mkdir(parents=True, exist_ok=True)
                    cache_payload = {
                        "nodes": [
                            {
                                "name": n.name,
                                "version": str(n.version),
                                "kind": n.kind,
                                "source": n.source,
                                "checksum": n.checksum,
                                "dependencies": n.dependencies,
                                "options": n.options,
                            }
                            for n in plan.nodes
                        ],
                    }
                    cached_plan_path.write_text(
                        json.dumps(cache_payload, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8",
                    )
                except Exception:
                    pass  # cache write failure is non-fatal

    if plan is None:
        print("nupm install: no resolution plan produced.", file=sys.stderr)
        return 1

    if not json_out:
        print(f"Plan resolved: {len(plan.nodes)} package(s) to install.")
        for node in plan.nodes:
            print(f"  -> [{node.kind}] {node.name} @ {node.version}")

    # Interactive mode: ask for confirmation before installing.
    if interactive and not dry_run and not json_out:
        if not sys.stdin.isatty():
            print("nupm: --interactive requires a TTY; proceeding automatically.",
                  file=sys.stderr)
        else:
            from . import ux

            if not ux.confirm("Install the above packages"):
                print("nupm install: aborted by user.")
                return 1

    lock = Lockfile()
    if target:
        lock.target = target.strip()

    # Pillar 4: pick the host-compatible artifact for every resolved node.
    artifacts = {node.key: _node_artifact(node, allow_source, target)
                 for node in plan.nodes}

    if dry_run:
        plan_payload = _plan_payload(plan, artifacts)
        if json_out:
            print(json.dumps({"dryRun": True, "packages": plan_payload},
                             indent=2, sort_keys=True))
        else:
            print(f"Dry run: {len(plan_payload)} package(s) would be installed:")
            for item in plan_payload:
                print(f"  -> [{item['kind']}] {item['name']} @ {item['version']} "
                      f"({item['reason']})")
            print("Dry run: no changes made.")
            from .errors import format_error

            print(format_error("0-05"), file=sys.stderr)
        return 0

    # DX #1: fetch every cache-miss archive in parallel before installing.
    to_fetch: dict[str, tuple[str, str, Any, str]] = {}
    if not offline:
        for node in plan.nodes:
            info = artifacts[node.key]
            url = info["url"]
            if info["source"] or not url:
                continue
            remote = (url.startswith("http://") or url.startswith("https://")
                      or url.endswith(".nupkg") or url.endswith(".zip"))
            if remote and not cache.has(node.name, node.version, node.kind):
                to_fetch[node.key] = (url, info["sha256"], info.get("signature"),
                                      node.name)

    if offline:
        missing = []
        for node in plan.nodes:
            info = artifacts[node.key]
            url = info["url"] or ""
            remote = (url.startswith("http://") or url.startswith("https://")
                      or url.endswith(".nupkg") or url.endswith(".zip"))
            if (remote or (info["source"] and url)) \
                    and not cache.has(node.name, node.version, node.kind):
                missing.append(f"{node.name}@{node.version}")
        if missing:
            print("nupm install: --offline but these packages are not cached: "
                  + ", ".join(missing), file=sys.stderr)
            return 1

    fetched: dict[str, Any] = {}
    if to_fetch:
        workers = max(1, min(jobs, len(to_fetch)))
        print(f"Fetching {len(to_fetch)} archive(s) in parallel (workers={workers})...")

        def _fetch(item: tuple[str, tuple[str, str, Any, str]]) -> tuple[str, Any]:
            key, (url, sha, sig, name) = item
            from .ux import Progress

            progress = Progress(name)
            try:
                # Never put user-controlled package names in a path: derive a
                # fixed-length digest instead (prevents .. / absolute traversal).
                # The file is kept after install so a re-install hits the
                # checksum fast path in downloader.download() instead of the
                # network.
                safe_name = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
                tmp_dest = cache.downloads_dir / f"{safe_name}.download"
                path = _download_with_retry(
                    registry, url, tmp_dest, expected_sha256=sha, signature=sig,
                    progress=progress)
                return key, path
            except Exception as exc:
                return key, exc
            finally:
                progress.finish()

        fetch_errors: list[str] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for key, payload in pool.map(_fetch, list(to_fetch.items())):
                if isinstance(payload, Exception):
                    fetch_errors.append(f"{key}: {payload}")
                else:
                    fetched[key] = payload

        if fetch_errors:
            for err in fetch_errors:
                print(f"nupm install: fetch failed: {err}", file=sys.stderr)
            if _graceful():
                print("nupm install: degraded - skipping failed fetches, continuing",
                      file=sys.stderr)
            else:
                print("nupm install: aborting on failed fetch(es)", file=sys.stderr)
                return 1

    from . import progress as _progress

    total_nodes = len(plan.nodes)
    progress_enabled = not json_out and sys.stderr.isatty()
    for idx, node in enumerate(plan.nodes, 1):
        info = artifacts[node.key]
        print(f"[{idx}/{total_nodes}] Installing [{node.kind}] {node.name} "
              f"@ {node.version} ({info['reason']})...")

        try:
            if info["source"]:
                # No prebuilt binary for this host: compile from source. A
                # heartbeat keeps the bar and jokes moving during a long build.
                with _progress.LiveProgress(f"build {node.name}", 1,
                                            enabled=progress_enabled):
                    ok = _install_from_source(node, cache, registry, info["url"],
                                              info["sha256"], info.get("signature"))
                if not ok:
                    if _graceful():
                        print(f"     warning: degraded: skipping {node.name} "
                              f"(source build failed)", file=sys.stderr)
                        continue
                    print(f"     error: source build failed for {node.name}",
                          file=sys.stderr)
                    return 1
            elif info["url"]:
                url = info["url"]
                remote = (url.startswith("http://") or url.startswith("https://")
                          or url.endswith(".nupkg") or url.endswith(".zip"))
                if remote and not cache.has(node.name, node.version, node.kind):
                    payload = fetched.get(node.key)
                    if isinstance(payload, Path):
                        try:
                            cache.store_archive_file(node.name, node.version,
                                                     payload, kind=node.kind,
                                                     metadata=node.options)
                            # Keep the checksum-addressed download: the next
                            # install/repair of this exact artifact is a cache
                            # hit. `nupm cache clean --all` removes it.
                        except Exception as exc:
                            if _graceful():
                                print(f"     warning: degraded: skipping {node.name} "
                                      f"(cache store failed: {exc})", file=sys.stderr)
                                continue
                            print(f"     warning: could not store {node.name}: {exc}")
                    elif isinstance(payload, (bytes, bytearray)):
                        # Backward-compat path (small in-memory downloads).
                        try:
                            cache.store_archive(node.name, node.version,
                                                bytes(payload), kind=node.kind,
                                                metadata=node.options)
                        except Exception as exc:
                            if _graceful():
                                print(f"     warning: degraded: skipping {node.name} "
                                      f"(cache store failed: {exc})", file=sys.stderr)
                                continue
                            print(f"     warning: could not store {node.name}: {exc}")
                    else:
                        print(f"     warning: {info['reason']} for {node.name}")
            else:
                print(f"     warning: {info['reason']} for {node.name}")

            handler = get_handler(node.kind)
            # --to <path>: install packages into <path>/.novium/ instead of the
            # default project store. The manifest and lockfile stay in the
            # actual project directory.
            install_dir = Path(install_to) if install_to else project_dir
            # Serialize project-store writes so concurrent `nupm` processes
            # cannot interleave rtree + extract and corrupt the project store.
            proj_lock = install_dir / ".novium" / ".nupm-project.lock"
            with FileLock(proj_lock), _progress.LiveProgress(
                    f"install {node.name}", 1, enabled=progress_enabled):
                handler.install(node, install_dir, cache)

            # Record the *actually chosen* artifact so the lockfile is platform-true.
            # Keyed by <kind>:<name> so lang:foo and cabi:foo coexist.
            lock.packages[node.key] = LockEntry(
                name=node.name,
                version=node.version,
                kind=node.kind,
                source=info["url"] or node.source,
                checksum=info["sha256"] or node.checksum,
                dependencies=node.dependencies,
                options=node.options,
            )
        except Exception as exc:
            if _graceful():
                print(f"     warning: degraded: skipping {node.name}: {exc}",
                      file=sys.stderr)
                continue
            raise

    if progress_enabled and total_nodes:
        sys.stderr.write("\r  " + _progress.bar(100.0) + " 100% "
                         f"({total_nodes}/{total_nodes}) installed\n")
        sys.stderr.flush()

    # Execute post-install hooks across domain handlers (degraded-safe).
    for handler in [get_handler(k) for k in ("cabi", "lang", "model", "dataset", "crate", "python", "skill", "hardware", "winget")]:
        try:
            handler.post_install(project_dir, plan.nodes)
        except Exception as exc:
            if _graceful():
                print(f"warning: degraded: post_install for {handler.kind}: {exc}",
                      file=sys.stderr)
            else:
                raise

    # Commit the manifest only now that every package resolved and installed, so
    # a failed `nupm add` leaves novium.json untouched. Written before the
    # lockfile so a manifest write failure never leaves a lock referencing a
    # dependency the manifest does not declare.
    if spec_applied:
        try:
            manifest.save(project_dir)
        except Exception as exc:
            if _graceful():
                print(f"warning: degraded: manifest write failed: {exc}", file=sys.stderr)
            else:
                raise

    # Snapshot the current lockfile + manifest before overwriting, so
    # `nupm rollback` can restore the previous working state.
    if not dry_run:  # pragma: no branch
        try:
            snapshot_dir = project_dir / ".novium"
            snapshot_dir.mkdir(parents=True, exist_ok=True)
            current_lock = project_dir / "novium.lock.json"
            if current_lock.is_file():
                shutil.copy2(current_lock, snapshot_dir / "lockfile.prev.json")
            current_manifest = project_dir / "novium.json"
            if current_manifest.is_file():
                shutil.copy2(current_manifest, snapshot_dir / "manifest.prev.json")
        except Exception:  # pragma: no cover - defensive
            pass  # snapshot failure must never block an install

    try:
        lock.save(project_dir)
    except Exception as exc:
        if _graceful():
            print(f"warning: degraded: lockfile write failed: {exc}", file=sys.stderr)
        else:
            raise
    try:
        stamp_lockfile(project_dir)  # keep the b/r auto-sync fingerprint fresh on every install
    except Exception as exc:
        if _graceful():
            print(f"warning: degraded: lockfile stamp failed: {exc}", file=sys.stderr)
        else:
            raise
    # Make every installed piece of software reachable on PATH via the
    # isolated Novium environment (.novium/env prepends each package's bin
    # directory to PATH on activation). Non-fatal: never rolls back a
    # successful install.
    if not dry_run:  # pragma: no branch
        try:
            _materialize_environment(project_dir, json_out=json_out)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"warning: could not materialize environment: {exc}",
                  file=sys.stderr)

    installed = len(lock.packages)
    print(f"Successfully installed and locked {installed} package(s).")

    # Remember that this project uses a registered source so `nupm register
    # sync` can re-propagate it everywhere when the source changes.
    if reg_used and applied_name:
        try:
            lock_for_ver = Lockfile.load(project_dir)
            version = DEFAULT_VERSION
            if lock_for_ver:  # pragma: no branch
                lock_entry = lock_for_ver.packages.get(f"{applied_kind}:{applied_name}")
                if lock_entry is not None:
                    version = str(lock_entry.version)
            record_usage(reg_name, str(project_dir), applied_name,
                         applied_kind, version)
        except Exception:
            pass

    _install_summary(started, len(plan.nodes), project_dir)
    _record_install_tools(project_dir)
    _audit_install("install.ok", project_dir, registry=registry_url or "")
    return 0
