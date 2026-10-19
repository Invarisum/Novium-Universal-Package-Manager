"""Install engine for NUPM: resolve -> select artifact -> fetch -> install -> lock.

Kept separate from the argparse front-end (``nupm.cli``) and the per-command
handlers (``nupm.commands``) so the resolution/install core can be imported and
tested without pulling in the CLI.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .cache import PackageCache
from .handlers import get_handler
from .lockfile import LockEntry, Lockfile
from .manifest import NoviumManifest
from .registry import PackageRegistry, RegistrySignatureError
from .resolver import DependencyResolver, ResolutionPlan, ResolvedNode
from .smart import stamp_lockfile


def parse_package_spec(spec_str: str, default_kind: str = "lang") -> tuple[str, str, str]:
    """Parse string of form [kind:]name[@version], e.g. cabi:runtime@1.0.0 or math@^1.2."""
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
    req = version if separator else "*"
    return name, req, kind


def _apply_dependency(manifest: NoviumManifest, name: str, req: str, kind: str) -> None:
    """Record a dependency on an in-memory manifest (no disk write).

    Kept pure so ``nupm add`` can plan/install first and only *commit* the
    manifest once the dependency actually resolves and installs.
    """
    if kind == "lang":
        manifest.dependencies[name] = req
    elif kind == "cabi":
        manifest.c_dependencies = [c for c in manifest.c_dependencies if c.get("name") != name]
        manifest.c_dependencies.append({"name": name, "version": req})
    elif kind == "model":
        manifest.model_dependencies = [m for m in manifest.model_dependencies if m.get("name") != name]
        manifest.model_dependencies.append({"name": name, "version": req})
    elif kind == "dataset":
        manifest.dataset_dependencies = [d for d in manifest.dataset_dependencies if d.get("name") != name]
        manifest.dataset_dependencies.append({"name": name, "version": req})
    elif kind == "python":
        manifest.python_dependencies[name] = req
    elif kind == "crate":
        manifest.crate_dependencies[name] = req
    elif kind == "skill":
        manifest.skill_dependencies = [s for s in manifest.skill_dependencies if s.get("name") != name]
        manifest.skill_dependencies.append({"name": name, "version": req})
    elif kind == "hardware":
        manifest.hardware_profiles = [h for h in manifest.hardware_profiles if h.get("name") != name]
        manifest.hardware_profiles.append({"name": name, "version": req})


def _load_registry_index(registry: PackageRegistry) -> dict[str, Any]:
    """Load a registry index, warning loudly (not silently) on failure.

    An unreachable/typo'd registry must not masquerade as "package not found";
    we surface the error and fall back to the local cache only. Signature and
    trust failures are *always* fatal and are never degraded away.
    """
    try:
        return registry.load_index().get("packages", {})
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
    locked_names = {key.split(":", 1)[-1] for key in lock.packages}
    for spec in manifest.all_dependencies():
        if spec.name.split(":", 1)[-1] not in locked_names:
            problems.append(f"'{spec.name}' is declared but absent from the lockfile")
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
    """Download an sdist for ``node`` and build it with the local toolchain."""

    from .builders import ProjectBuilder
    from .security import safe_extract

    if not url:
        return False
    try:
        data = registry.download_package(url, expected_sha256=expected_sha256,
                                         signature=signature)
    except Exception as exc:
        print(f"  warning: could not fetch source for {node.name}: {exc}")
        return False

    tmp = Path(tempfile.mkdtemp(prefix="nupm-src-"))
    try:
        safe_extract(data, tmp)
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
    registry_url: str = "",
    package_spec: str | None = None,
    allow_source: bool = True,
    jobs: int = 8,
    require_signature: bool = False,
    publisher_key: str = "",
    dry_run: bool = False,
    json_out: bool = False,
    frozen: bool = False,
    offline: bool = False,
) -> int:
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
        plan = resolver.resolve(all_specs, available_packages=reg_index)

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
                return key, registry.download_package(url, expected_sha256=sha, signature=sig)
            except Exception as exc:
                return key, exc

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for key, payload in pool.map(_fetch, list(to_fetch.items())):
                fetched[key] = payload

    for node in plan.nodes:
        info = artifacts[node.key]
        print(f"  -> Installing [{node.kind}] {node.name} @ {node.version} "
              f"({info['reason']})...")

        if info["source"]:
            # No prebuilt binary for this host: compile from source.
            _install_from_source(node, cache, registry, info["url"],
                                 info["sha256"], info.get("signature"))
        elif info["url"]:
            url = info["url"]
            remote = (url.startswith("http://") or url.startswith("https://")
                      or url.endswith(".nupkg") or url.endswith(".zip"))
            if remote and not cache.has(node.name, node.version, node.kind):
                payload = fetched.get(node.key)
                if isinstance(payload, (bytes, bytearray)):
                    try:
                        cache.store_archive(node.name, node.version, bytes(payload),
                                            kind=node.kind, metadata=node.options)
                    except Exception as exc:
                        print(f"     warning: could not store {node.name}: {exc}")
                elif isinstance(payload, Exception):
                    print(f"     warning: could not download {node.name}: {payload}")
        else:
            print(f"     warning: {info['reason']} for {node.name}")

        handler = get_handler(node.kind)
        handler.install(node, project_dir, cache)

        # Record the *actually chosen* artifact so the lockfile is platform-true.
        lock.packages[node.name] = LockEntry(
            name=node.name,
            version=node.version,
            kind=node.kind,
            source=info["url"] or node.source,
            checksum=info["sha256"] or node.checksum,
            dependencies=node.dependencies,
            options=node.options,
        )

    # Execute post-install hooks across domain handlers
    for handler in [get_handler(k) for k in ("cabi", "lang", "model", "dataset", "crate", "python", "skill", "hardware")]:
        handler.post_install(project_dir, plan.nodes)

    # Commit the manifest only now that every package resolved and installed, so
    # a failed `nupm add` leaves novium.json untouched. Written before the
    # lockfile so a manifest write failure never leaves a lock referencing a
    # dependency the manifest does not declare.
    if spec_applied:
        manifest.save(project_dir)
    lock.save(project_dir)
    stamp_lockfile(project_dir)  # keep the b/r auto-sync fingerprint fresh on every install
    print(f"Successfully installed and locked {len(plan.nodes)} package(s).")
    return 0
