"""Install engine for NUPM: resolve -> select artifact -> fetch -> install -> lock.

Kept separate from the argparse front-end (``nupm.cli``) and the per-command
handlers (``nupm.commands``) so the resolution/install core can be imported and
tested without pulling in the CLI.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import config_bool, config_int, config_str, load_config
from .cache import PackageCache
from .handlers import get_handler
from .locking import FileLock
from .lockfile import LockEntry, Lockfile
from .manifest import NoviumManifest, SemVer
from .registry import PackageRegistry, RegistrySignatureError
from .resolver import DependencyResolver, ResolutionPlan, ResolvedNode
from .security import safe_join
from .smart import stamp_lockfile

#: Global advisory lock so concurrent `nupm` processes (different projects,
#: CI matrix jobs, background auto-update daemon) cannot corrupt the shared
#: cache or each other's project stores.
GLOBAL_OP_LOCK_PATH: Path | None = None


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

    # Build a lookup of current requirements by (kind, name).
    current_reqs: dict[tuple[str, str], str] = {}
    for spec in manifest.all_dependencies():
        current_reqs[(spec.kind, spec.name)] = spec.requirement

    for key, entry in sorted(lock.packages.items()):
        name = entry.name
        kind = entry.kind
        current_ver = entry.version
        current_req = current_reqs.get((kind, name), str(current_ver))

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
        for v_str, meta in versions.items():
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
        best = candidates[0]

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
        old_req = current_req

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

    reg_debug = {} if offline else _load_registry_index(registry)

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
        elif not dry_run:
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
    """
    raw = spec_str.strip()
    kind = default_kind

    if ":" in raw and not (raw.startswith("http://") or raw.startswith("https://") or raw.startswith("file://")):
        prefix, rest = raw.split(":", 1)
        if prefix in ("lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware"):
            kind = prefix
            raw = rest

    name, separator, version = raw.partition("@")
    if not name:
        raise ValueError(f"Invalid package specifier: {spec_str}")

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


def _apply_dependency(manifest: NoviumManifest, name: str, req: str, kind: str,
                      source: str = "", editable: bool = False) -> None:
    """Record a dependency on an in-memory manifest (no disk write).

    Kept pure so ``nupm add`` can plan/install first and only *commit* the
    manifest once the dependency actually resolves and installs.
    """
    dep = {"name": name, "version": req}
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


def _node_artifact(node: ResolvedNode, allow_source: bool) -> dict[str, Any]:
    """Pick the host-compatible artifact for a resolved node (Pillar 4).

    Registry entries may advertise an ``artifacts`` list (platform wheels,
    universal binaries, sdists). When present we select the best match for this
    host; otherwise we fall back to the entry's declared ``source``.
    """
    from .platform_tag import select_artifact

    arts = node.options.get("artifacts")
    if isinstance(arts, list) and arts:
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
            archive_path = registry.download_package_to_file(
                url, archive_path,
                expected_sha256=expected_sha256, signature=signature)
        except Exception as exc:
            print(f"  warning: could not fetch source for {node.name}: {exc}")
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
    skip_fast_path: bool = False,
) -> int:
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
            frozen, offline, editable, skip_fast_path,
        )
    finally:
        if lock_acquired:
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
    skip_fast_path: bool = False,
) -> int:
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
    dry_run = config_bool(cfg, "dry_run", "NOVIUM_DRY_RUN", dry_run, False)
    json_out = config_bool(cfg, "json_out", "NOVIUM_JSON", json_out, False)
    frozen = config_bool(cfg, "frozen", "NOVIUM_FROZEN", frozen, False)
    offline = config_bool(cfg, "offline", "NOVIUM_OFFLINE", offline, False)
    editable = config_bool(cfg, "editable", "NOVIUM_EDITABLE", editable, False)

    manifest = NoviumManifest.load(project_dir)
    cache = PackageCache()
    offline = offline or os.environ.get("NOVIUM_OFFLINE", "").strip() in ("1", "true", "yes")
    frozen = frozen or os.environ.get("NOVIUM_FROZEN", "").strip() in ("1", "true", "yes")
    trust_store = None
    if publisher_key or require_signature:
        from .signing import default_trust_store
        trust_store = default_trust_store()
        if publisher_key:
            trust_store.pin_key(publisher_key)
    registry = PackageRegistry(registry_url, trust_store=trust_store,
                               require_signature=require_signature)

    spec_applied = False
    if package_spec:
        name, req, kind = parse_package_spec(package_spec)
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
            if spec_applied:
                manifest.save(project_dir)
            lock.save(project_dir)
            stamp_lockfile(project_dir)
            print(f"Successfully added editable package [{kind}] {name} from {req} "
                  f"({method}).")
            return 0
        else:
            _apply_dependency(manifest, name, req, kind)
            spec_applied = True

    all_specs = manifest.all_dependencies()
    if not all_specs:
        if json_out:
            print(json.dumps({"dryRun": dry_run, "packages": []}, indent=2, sort_keys=True))
            return 0
        print("No dependencies declared in manifest.")
        if dry_run:
            return 0
        # Still write a deterministic (empty) lockfile so smart b/r can stamp
        # a fingerprint and stop re-syncing on every build.
        if spec_applied:
            manifest.save(project_dir)
        Lockfile().save(project_dir)
        stamp_lockfile(project_dir)  # manifestFingerprint must survive this path too
        return 0

    # Fast path: lockfile is current (contentHash matches manifest fingerprint)
    # and every locked package is already in the cache -> skip resolution entirely.
    if not skip_fast_path and not package_spec and not dry_run and not frozen and not offline:
        lock_candidate = Lockfile.load(project_dir)
        if lock_candidate and lock_candidate.packages:
            from .smart import manifest_fingerprint
            fp_ok = str(lock_candidate.content_hash) and True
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
                            print("Lockfile current and all packages cached — skipping resolution.")
                        stamp_lockfile(project_dir)
                        print(f"Successfully installed and locked {len(lock_candidate.packages)} package(s).")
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

        # Augment registry index with packages currently in local cache
        for cached in cache.list_packages():
            reg_index.setdefault(cached.name, {})[str(cached.version)] = {
                "kind": cached.kind,
                "source": str(cached.path),
                "checksum": cached.checksum,
                "dependencies": cached.metadata.get("dependencies", {}),
                **cached.metadata,
            }
            # Kind-aware bucket too, so lang:foo vs cabi:foo stay distinct.
            reg_index.setdefault(f"{cached.kind}:{cached.name}", {})[str(cached.version)] = {
                "kind": cached.kind,
                "source": str(cached.path),
                "checksum": cached.checksum,
                "dependencies": cached.metadata.get("dependencies", {}),
                **cached.metadata,
            }

        resolver = DependencyResolver()

        # Resolution cache: skip re-resolution when the manifest fingerprint
        # and registry content haven't changed since the last successful resolve.
        from .smart import manifest_fingerprint

        cache_key = f"{manifest_fingerprint(project_dir)}:{hash_json(reg_index)}"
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
                plan = ResolutionPlan(
                    nodes=cached_nodes,
                    chosen={n.name: n.version for n in cached_nodes},
                    chosen_by_key={n.key: n.version for n in cached_nodes},
                )
                use_cached = True
            except Exception:
                use_cached = False

        if not use_cached:
            plan = resolver.resolve(all_specs, available_packages=reg_index)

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

    if not json_out:
        print(f"Plan resolved: {len(plan.nodes)} package(s) to install.")

    lock = Lockfile()

    # Pillar 4: pick the host-compatible artifact for every resolved node.
    artifacts = {node.key: _node_artifact(node, allow_source) for node in plan.nodes}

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
        return 0

    # DX #1: fetch every cache-miss archive in parallel before installing.
    to_fetch: dict[str, tuple[str, str, Any]] = {}
    if not offline:
        for node in plan.nodes:
            info = artifacts[node.key]
            url = info["url"]
            if info["source"] or not url:
                continue
            remote = (url.startswith("http://") or url.startswith("https://")
                      or url.endswith(".nupkg") or url.endswith(".zip"))
            if remote and not cache.has(node.name, node.version, node.kind):
                to_fetch[node.key] = (url, info["sha256"], info.get("signature"))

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

        def _fetch(item: tuple[str, tuple[str, str, Any]]) -> tuple[str, Any]:
            key, (url, sha, sig) = item
            try:
                tmp_dest = cache.downloads_dir / f"{key.replace(':', '_')}.download"
                path = registry.download_package_to_file(
                    url, tmp_dest, expected_sha256=sha, signature=sig)
                return key, path
            except Exception as exc:
                return key, exc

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
                print("nupm install: degraded — skipping failed fetches, continuing",
                      file=sys.stderr)
            else:
                print("nupm install: aborting on failed fetch(es)", file=sys.stderr)
                return 1

    for node in plan.nodes:
        info = artifacts[node.key]
        print(f"  -> Installing [{node.kind}] {node.name} @ {node.version} "
              f"({info['reason']})...")

        try:
            if info["source"]:
                # No prebuilt binary for this host: compile from source.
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
                    if isinstance(payload, Exception):
                        if _graceful():
                            print(f"     warning: degraded: skipping {node.name} "
                                  f"(fetch failed: {payload})", file=sys.stderr)
                            continue
                        print(f"     error: could not download {node.name}: {payload}",
                              file=sys.stderr)
                        return 1
                    if isinstance(payload, Path):
                        try:
                            cache.store_archive_file(node.name, node.version,
                                                     payload, kind=node.kind,
                                                     metadata=node.options)
                            payload.unlink(missing_ok=True)  # temp file consumed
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
            # Serialize project-store writes so concurrent `nupm` processes
            # cannot interleave rtree + extract and corrupt the project store.
            proj_lock = project_dir / ".novium" / ".nupm-project.lock"
            with FileLock(proj_lock):
                handler.install(node, project_dir, cache)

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

    # Execute post-install hooks across domain handlers (degraded-safe).
    for handler in [get_handler(k) for k in ("cabi", "lang", "model", "dataset", "crate", "python", "skill", "hardware")]:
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
    installed = len(lock.packages)
    print(f"Successfully installed and locked {installed} package(s).")
    return 0
