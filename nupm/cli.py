"""Command-Line Interface (CLI) for Novium Universal Package Manager (NUPM)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from .cache import PackageCache
from .handlers import get_handler
from .lockfile import LockEntry, Lockfile
from .manifest import DependencySpec, NoviumManifest, SemVer
from .registry import PackageRegistry
from .resolver import DependencyResolver, ResolvedNode
from .smart import stamp_lockfile
from .workspace import WorkspaceManager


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
                "source": match.source,
                "reason": match.reason,
            }
        return {"url": "", "sha256": "", "source": False,
                "reason": "no compatible artifact for host"}
    return {"url": node.source, "sha256": node.checksum,
            "source": False, "reason": "declared source"}


def _install_from_source(node: ResolvedNode, cache: PackageCache,
                         registry: PackageRegistry, url: str,
                         expected_sha256: str = "") -> bool:
    """Download an sdist for ``node`` and build it with the local toolchain."""
    import shutil
    import tempfile

    from .builders import ProjectBuilder
    from .security import safe_extract

    if not url:
        return False
    try:
        data = registry.download_package(url, expected_sha256=expected_sha256)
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


def execute_install(
    project_dir: Path,
    registry_url: str = "",
    package_spec: str | None = None,
    allow_source: bool = True,
    jobs: int = 8,
) -> int:
    manifest = NoviumManifest.load(project_dir)
    cache = PackageCache()
    registry = PackageRegistry(registry_url)

    if package_spec:
        name, req, kind = parse_package_spec(package_spec)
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
        manifest.save(project_dir)

    all_specs = manifest.all_dependencies()
    if not all_specs:
        print("No dependencies declared in manifest.")
        # Still write a deterministic (empty) lockfile so smart b/r can stamp
        # a fingerprint and stop re-syncing on every build.
        Lockfile().save(project_dir)
        stamp_lockfile(project_dir)  # manifestFingerprint must survive this path too
        return 0

    print(f"Resolving {len(all_specs)} dependency requirement(s)...")

    # Fetch available packages from registry
    try:
        reg_index = registry.load_index().get("packages", {})
    except Exception as e:
        reg_index = {}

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

    print(f"Plan resolved: {len(plan.nodes)} package(s) to install.")

    lock = Lockfile()

    # Pillar 4: pick the host-compatible artifact for every resolved node.
    artifacts = {node.key: _node_artifact(node, allow_source) for node in plan.nodes}

    # DX #1: fetch every cache-miss archive in parallel before installing.
    to_fetch: dict[str, tuple[str, str]] = {}
    for node in plan.nodes:
        info = artifacts[node.key]
        url = info["url"]
        if info["source"] or not url:
            continue
        remote = (url.startswith("http://") or url.startswith("https://")
                  or url.endswith(".nupkg") or url.endswith(".zip"))
        if remote and not cache.has(node.name, node.version, node.kind):
            to_fetch[node.key] = (url, info["sha256"])

    fetched: dict[str, Any] = {}
    if to_fetch:
        workers = max(1, min(jobs, len(to_fetch)))
        print(f"Fetching {len(to_fetch)} archive(s) in parallel (workers={workers})...")

        def _fetch(item: tuple[str, tuple[str, str]]) -> tuple[str, Any]:
            key, (url, sha) = item
            try:
                return key, registry.download_package(url, expected_sha256=sha)
            except Exception as exc:  # noqa: BLE001 - reported, not raised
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
            _install_from_source(node, cache, registry, info["url"], info["sha256"])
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
                    except Exception as exc:  # noqa: BLE001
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

    lock.save(project_dir)
    stamp_lockfile(project_dir)  # keep the b/r auto-sync fingerprint fresh on every install
    print(f"Successfully installed and locked {len(plan.nodes)} package(s).")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.path or ".").resolve()
    manifest_file = dest / "novium.json"
    if manifest_file.exists() and not args.force:
        print(f"Error: {manifest_file} already exists. Use --force to overwrite.", file=sys.stderr)
        return 1

    name = args.name or dest.name.lower().replace(" ", "-")
    kind = args.kind or "lang"

    m = NoviumManifest(
        name=name,
        version="0.1.0",
        edition=args.edition or "2024",
        kind=kind,
        description=f"Novium {kind} module {name}",
        license="MIT",
    )
    saved = m.save(dest)
    print(f"Created new Novium package manifest: {saved}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    return execute_install(Path.cwd(), registry_url=args.registry or "",
                           package_spec=args.package,
                           allow_source=not getattr(args, "no_source", False),
                           jobs=int(getattr(args, "jobs", 8)))


def cmd_remove(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    name = args.package

    removed = False
    if name in m.dependencies:
        del m.dependencies[name]
        removed = True
    m.c_dependencies = [c for c in m.c_dependencies if c.get("name") != name]
    m.model_dependencies = [x for x in m.model_dependencies if x.get("name") != name]
    m.dataset_dependencies = [x for x in m.dataset_dependencies if x.get("name") != name]
    if name in m.python_dependencies:
        del m.python_dependencies[name]
        removed = True
    if name in m.crate_dependencies:
        del m.crate_dependencies[name]
        removed = True
    m.skill_dependencies = [x for x in m.skill_dependencies if x.get("name") != name]
    m.hardware_profiles = [x for x in m.hardware_profiles if x.get("name") != name]

    m.save(p_dir)
    print(f"Removed dependency '{name}'. Updating packages...")
    return execute_install(p_dir, registry_url=args.registry or "",
                           allow_source=not getattr(args, "no_source", False),
                           jobs=int(getattr(args, "jobs", 8)))


def cmd_install(args: argparse.Namespace) -> int:
    return execute_install(Path.cwd(), registry_url=args.registry or "",
                           allow_source=not getattr(args, "no_source", False),
                           jobs=int(getattr(args, "jobs", 8)))


def cmd_list(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        print("No packages locked. Run `nupm install` first.")
        return 0

    print(f"Locked packages in {p_dir.name} (lockfile v{lock.version}):")
    for name, entry in sorted(lock.packages.items()):
        if args.kind and entry.kind != args.kind:
            continue
        print(f"  - [{entry.kind}] {name} v{entry.version} (source: {entry.source or 'local'})")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    p_dir = Path(args.path or ".").resolve()
    out_dir = Path(args.out).resolve() if args.out else None
    archive, meta = PackageRegistry.pack(p_dir, out_dir)
    print(f"Successfully packaged: {archive}")
    print(f"Checksum (sha256): {meta['sha256']}")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    p_dir = Path(args.path or ".").resolve()
    reg_path = Path(args.registry).resolve() if args.registry else Path.home() / ".novium" / "local-registry"
    meta = PackageRegistry.publish_local(p_dir, reg_path)
    print(f"Published {meta['name']}@{meta['version']} to {reg_path}")
    return 0


def cmd_cache(args: argparse.Namespace) -> int:
    cache = PackageCache()
    if args.action == "list":
        pkgs = cache.list_packages(kind=args.kind)
        print(f"Novium Global Package Cache ({cache.root}):")
        if not pkgs:
            print("  (Cache is empty)")
        for p in pkgs:
            print(f"  - [{p.kind}] {p.name} v{p.version} -> {p.path}")
    elif args.action == "clean":
        count = cache.clean()
        print(f"Cleaned {count} item(s) from global cache.")
    elif args.action == "verify":
        result = cache.verify(kind=args.kind)
        n_ok = len(result["ok"])
        print(f"Verifying integrity of {n_ok + len(result['corrupt']) + len(result['missing_meta'])} cached package(s)...")
        for label in result["ok"]:
            print(f"  [ok] {label}")
        for label in result["missing_meta"]:
            print(f"  [unverifiable] {label}")
        for label in result["corrupt"]:
            print(f"  [CORRUPT] {label}")
        if result["corrupt"]:
            return 1
        print("Cache verify complete: no corruption detected.")
    return 0


def cmd_outdated(args: argparse.Namespace) -> int:
    """Compare lockfile pins against registry/cache: what could upgrade?"""
    from .manifest import VersionConstraint

    p_dir = Path.cwd()
    manifest = NoviumManifest.load(p_dir)
    cache = PackageCache()
    registry = PackageRegistry(args.registry or "")
    try:
        reg_index = registry.load_index().get("packages", {})
    except Exception:
        reg_index = {}
    for cached in cache.list_packages():
        reg_index.setdefault(cached.name, {})[str(cached.version)] = {
            "kind": cached.kind, "source": str(cached.path),
            "checksum": cached.checksum,
            "dependencies": cached.metadata.get("dependencies", {}),
            **cached.metadata,
        }
    lock = Lockfile.load(p_dir)
    locked = {e.name: e for e in (lock.packages.values() if lock else [])}
    rows: list[str] = []
    for spec in manifest.all_dependencies():
        avail = reg_index.get(spec.name, {})
        if not avail:
            rows.append(f"  - {spec.kind}:{spec.name} {spec.requirement}: no registry data")
            continue
        c = VersionConstraint(spec.requirement)
        satisfying = sorted(
            (SemVer.parse(v) for v in avail if isinstance(v, str) and c.satisfies(SemVer.parse(v))),
            reverse=True)
        if not satisfying:
            rows.append(f"  - {spec.kind}:{spec.name} {spec.requirement}: NO version satisfies")
            continue
        newest = satisfying[0]
        cur = locked.get(spec.name)
        cur_v = str(cur.version) if cur else "(not locked)"
        flag = "UP-TO-DATE" if cur and cur.version == newest else "UPDATE AVAILABLE"
        rows.append(f"  [{flag}] {spec.kind}:{spec.name}: locked {cur_v}, newest matching {newest}")
    print(f"Outdated check for {manifest.name} ({len(rows)} requirement(s)):")
    for r in rows:
        print(r)
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """Project-level audit: manifest validity + lockfile coherence."""
    from .manifest import ManifestError

    p_dir = Path.cwd()
    problems: list[str] = []
    try:
        m = NoviumManifest.load(p_dir)
        m.validate()
        print(f"manifest {m.name}@{m.version}: OK")
    except ManifestError as exc:
        problems.append(f"manifest: {exc}")
    lock = Lockfile.load(p_dir)
    if lock is None:
        print("no lockfile (run `nupm install` first)")
    else:
        for prob in lock.verify_checksums():
            problems.append(f"lockfile: {prob}")
        if not lock.verify_checksums():
            print(f"lockfile: OK ({len(lock.packages)} package(s))")
    ws = WorkspaceManager(p_dir)
    for f in ws.audit():
        if str(p_dir.resolve()) in str(f.location) or "manifest" in f.title.lower():
            problems.append(f"[{f.severity}] {f.title}: {f.details}")
    if problems:
        print(f"audit: {len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("audit: clean.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Environment doctor: cache root, registry reachability, toolchains."""
    import shutil as _shutil

    cache = PackageCache()
    print(f"cache root: {cache.root} ({'exists' if cache.root.is_dir() else 'MISSING'})")
    print(f"packages: {len(cache.list_packages())} cached")
    reg_url = args.registry or os.environ.get("NOVIUM_REGISTRY", "") or "(none configured)"
    print(f"registry: {reg_url}")
    if args.registry:
        try:
            idx = PackageRegistry(args.registry).load_index()
            print(f"  reachable: {len(idx.get('packages', {}))} package(s) indexed")
        except Exception as exc:
            print(f"  UNREACHABLE: {exc}")
            return 1
    for tool in ("cmake", "ninja", "go", "cargo", "node", "python"):
        found = _shutil.which(tool)
        print(f"  tool {tool}: {found or 'NOT ON PATH'}")
    ws = WorkspaceManager(Path.cwd())
    print(f"workspace: {ws.root} ({len(ws.members)} member(s))")
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    """Validate (and optionally print) the novium.json in --path."""
    from .manifest import ManifestError

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    try:
        m = NoviumManifest.load(p_dir)
        m.validate()
    except ManifestError as exc:
        print(f"manifest INVALID in {p_dir}: {exc}", file=sys.stderr)
        return 1
    eco = m.ecosystem or {}
    print(f"manifest {m.name}@{m.version} (kind={m.kind}, edition={m.edition}): OK")
    print(f"  dependencies: {len(m.all_dependencies())} across 8 domains")
    print(f"  stress hook: {eco.get('stress', {}).get('suite', '(missing)')}")
    print(f"  nupm hook: {'present' if eco.get('nupm') else '(missing)'}")
    if getattr(args, "json", False):
        print(m.to_json())
    return 0


def cmd_stress(args: argparse.Namespace) -> int:
    """Delegate to the Universal Stress Framework (Novium Test framework/).

    Resolves the default `--only` filter from the project's own
    ``ecosystem.stress.suite`` so `nupm stress` in any folder runs exactly
    that folder's suite without the caller naming it. With ``--changed`` the
    filter comes from git change detection instead, and ``--reuse`` fills
    unexecuted suites from a cached report so one command yields full-scope
    results in a fraction of the time.
    """
    import subprocess as _sp

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    only = (getattr(args, "only", "") or "").strip()
    if not only and not getattr(args, "changed", False):
        try:
            m = NoviumManifest.load(p_dir)
            only = str((m.ecosystem or {}).get("stress", {}).get("suite", ""))
        except Exception:
            only = ""
    # Find the framework dir: workspace root wins, else sibling lookup.
    ws = WorkspaceManager(p_dir)
    tf_dir = ws.root / "Novium Test framework"
    if not (tf_dir / "novium_stress").is_dir():
        print("stress framework not found (Novium Test framework/novium_stress missing)",
              file=sys.stderr)
        return 1
    cmd = [sys.executable, "-m", "novium_stress", "--tier", args.tier]
    if getattr(args, "changed", False):
        cmd.append("--changed")
        base = (getattr(args, "base", "") or "").strip()
        if base:
            cmd += ["--base", base]
    # --only is always forwarded: the framework intersects it with the change
    # selection instead of replacing it.
    if only:
        cmd += ["--only", only]
    reuse = (getattr(args, "reuse", "") or "").strip()
    if reuse:
        if reuse == "auto":
            reuse = _newest_report(ws.root) or ""
            if not reuse:
                print("nupm stress: --reuse auto found no cached report; running without reuse")
        if reuse:
            cmd += ["--reuse", reuse]
    extra = (getattr(args, "extra_args", "") or "").strip()
    if extra:
        cmd += extra.split()
    print(f"running: {' '.join(cmd)}  (cwd={tf_dir})", flush=True)
    try:
        rc = _sp.run(cmd, cwd=tf_dir).returncode
    except Exception as exc:
        print(f"nupm stress: failed to launch framework: {exc}", file=sys.stderr)
        return 1
    return int(rc)


def _report_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _newest_report(workspace_root: Path) -> str:
    """Newest campaign JSON in <workspace>/stress-artifacts, or ''."""
    art = Path(workspace_root) / "stress-artifacts"
    if not art.is_dir():
        return ""
    cands = sorted(
        (p for p in art.glob("stress-*.json")
         if "config" not in p.name and "baseline" not in p.name),
        key=_report_mtime,
    )
    cands = [p for p in cands if _report_mtime(p) > 0]
    return str(cands[-1]) if cands else ""


def cmd_workspace(args: argparse.Namespace) -> int:
    ws = WorkspaceManager(args.path)
    if args.action == "status":
        print(f"Novium Workspace: {ws.root}")
        print(f"Registered members ({len(ws.members)}):")
        for key, mem in sorted(ws.members.items()):
            ver = mem.manifest.version if mem.manifest else "unknown"
            status_str = "OK" if mem.path.is_dir() else "MISSING"
            print(f"  [{status_str}] {key:12} : {mem.path.name} (v{ver}) - {mem.role}")
    elif args.action == "audit":
        findings = ws.audit()
        print(f"Novium Stack Workspace Audit ({len(findings)} findings):")
        if not findings:
            print("  All stack contracts and headers are compliant!")
        for f in findings:
            print(f"  [{f.severity}] {f.title}: {f.details} ({f.location})")
    elif args.action == "sync":
        res = ws.sync()
        print("Workspace synchronized:")
        print(f"  Linked includes: {len(res['linked_includes'])}")
        print(f"  Linked libraries: {len(res['linked_libraries'])}")
        print("  Generated .novium-cdeps.json across workspace.")
    elif args.action == "build":
        print(f"Building entire Novium stack in dependency order (profile: {args.profile})...")
        results = ws.build_all(profile=args.profile)
        for key, r in results.items():
            status = "PASS" if r.success else "FAIL"
            print(f"  [{status}] {key} ({r.system}): rc={r.returncode}")
            if not r.success:
                print(f"       {r.output[:200]}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    reg_dir = Path(args.dir or Path.home() / ".novium" / "local-registry").resolve()
    PackageRegistry.serve(reg_dir, host=args.host, port=args.port)
    return 0


def cmd_export_cdeps(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    nodes: list[ResolvedNode] = []
    if lock:
        for name, entry in lock.packages.items():
            nodes.append(ResolvedNode(
                name=name,
                version=entry.version,
                kind=entry.kind,
                source=entry.source,
                checksum=entry.checksum,
                dependencies=entry.dependencies,
                options=entry.options,
            ))
    handler = get_handler("cabi")
    handler.post_install(p_dir, nodes)
    print(f"Generated {p_dir / '.novium-cdeps.json'}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    name = args.package
    cache = PackageCache()
    pkgs = [p for p in cache.list_packages() if p.name == name]
    if pkgs:
        latest = sorted(pkgs, key=lambda x: x.version, reverse=True)[0]
        meta = latest.metadata
        print(f"Package: {latest.name}")
        print(f"  Kind:        {latest.kind}")
        print(f"  Version:     {latest.version}")
        print(f"  Path:        {latest.path}")
        print(f"  Checksum:    {latest.checksum}")
        if meta.get("description"):
            print(f"  Description: {meta['description']}")
        if meta.get("license"):
            print(f"  License:     {meta['license']}")
        deps = meta.get("dependencies", {})
        if deps:
            print("  Dependencies:")
            for d_name, d_req in deps.items():
                print(f"    - {d_name} ({d_req})")
        return 0

    # Fallback to project lockfile (kind-aware keys first, plain name second)
    lock = Lockfile.load(Path.cwd())
    if lock:
        entry = lock.packages.get(name) or next(
            (e for k, e in lock.packages.items() if k.split(":", 1)[-1] == name), None)
        if entry is not None:
            print(f"Package (Locked in project): {entry.name}")
            print(f"  Kind:        {entry.kind}")
            print(f"  Version:     {entry.version}")
            print(f"  Source:      {entry.source or 'local'}")
            print(f"  Checksum:    {entry.checksum}")
            if entry.dependencies:
                print("  Dependencies:")
                for d_name, d_req in entry.dependencies.items():
                    print(f"    - {d_name} ({d_req})")
            return 0

    print(f"Package '{name}' not found in cache or local project.", file=sys.stderr)
    return 1


def cmd_tree(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    lock = Lockfile.load(p_dir)
    print(f"{m.name} v{m.version} ({p_dir})")

    if not lock or not lock.packages:
        print("  (No packages locked or installed. Run `nupm install` first.)")
        return 0

    direct_deps = {d.name for d in m.all_dependencies()}

    def print_node(pkg_name: str, prefix: str = "", is_last: bool = True, visited: set[str] | None = None) -> None:
        if visited is None:
            visited = set()
        connector = "\\-- " if is_last else "+-- "
        entry = lock.packages.get(pkg_name) or next(
            (e for k, e in lock.packages.items() if k.split(":", 1)[-1] == pkg_name), None)
        if not entry:
            print(f"{prefix}{connector}{pkg_name} (unresolved)")
            return

        cycle = pkg_name in visited
        print(f"{prefix}{connector}[{entry.kind}] {entry.name} v{entry.version}{' (cycle)' if cycle else ''}")
        if cycle:
            return

        child_visited = set(visited)
        child_visited.add(pkg_name)
        next_prefix = prefix + ("    " if is_last else "|   ")
        deps = sorted(entry.dependencies.items())
        for idx, (dep_name, _) in enumerate(deps):
            dep_is_last = (idx == len(deps) - 1)
            print_node(dep_name, next_prefix, dep_is_last, child_visited)

    def lock_has(dep_name: str) -> bool:
        return dep_name in lock.packages or any(
            k.split(":", 1)[-1] == dep_name for k in lock.packages)
    direct_list = sorted(d for d in direct_deps if lock_has(d))
    if not direct_list:
        direct_list = sorted(lock.packages.keys())
    for idx, d_name in enumerate(direct_list):
        is_last = (idx == len(direct_list) - 1)
        print_node(d_name, "", is_last)
    return 0


def cmd_why(args: argparse.Namespace) -> int:
    target = args.package
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    lock = Lockfile.load(p_dir)

    direct_names = {d.name: d for d in m.all_dependencies()}
    found_reasons: list[str] = []

    if target in direct_names:
        d = direct_names[target]
        found_reasons.append(f"Direct dependency in novium.json ([{d.kind}] requirement: {d.requirement})")

    if lock and lock.packages:
        for p_name, entry in lock.packages.items():
            if target in entry.dependencies:
                req = entry.dependencies[target]
                found_reasons.append(f"Dependency of [{entry.kind}] {p_name} v{entry.version} (requirement: {req})")

    if not found_reasons:
        print(f"'{target}' is not required by any manifest dependency or locked package.")
        return 1

    print(f"Why '{target}' is present in {p_dir.name}:")
    for r in found_reasons:
        print(f"  -> {r}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        print("No packages locked. Nothing to verify.")
        return 0

    print(f"Verifying integrity of {len(lock.packages)} package(s) in {p_dir.name}...")
    problems = lock.verify_checksums()
    for prob in problems:
        print(f"  [LOCKFILE] {prob}")
    issues = len(problems)
    from .cache import local_store_dir

    for name, entry in sorted(lock.packages.items()):
        folder = local_store_dir(p_dir, entry.kind, name, entry.version)
        if not folder.is_dir():
            print(f"  [MISSING] [{entry.kind}] {name} v{entry.version} not found at {folder}")
            issues += 1
            continue

        pkg_json = folder / ".novium-package.json"
        if not pkg_json.is_file():
            print(f"  [CORRUPT] [{entry.kind}] {name} v{entry.version} is missing .novium-package.json")
            issues += 1
            continue

        try:
            meta = json.loads(pkg_json.read_text(encoding="utf-8"))
            if entry.checksum and meta.get("checksum") and entry.checksum != meta.get("checksum"):
                print(f"  [CHECKSUM MISMATCH] [{entry.kind}] {name}: expected {entry.checksum}, got {meta.get('checksum')}")
                issues += 1
        except Exception as e:
            print(f"  [ERROR] [{entry.kind}] {name}: {e}")
            issues += 1

    if issues == 0:
        print("All installed packages verified and match lockfile.")
        return 0
    else:
        print(f"Verification completed with {issues} issue(s) detected.", file=sys.stderr)
        return 1


def cmd_clean(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    novium_dir = p_dir / ".novium"
    cleaned: list[str] = []

    if args.all:
        if novium_dir.is_dir():
            shutil.rmtree(novium_dir, ignore_errors=True)
            cleaned.append(str(novium_dir))
        lock_file = p_dir / "novium.lock.json"
        if lock_file.is_file():
            lock_file.unlink(missing_ok=True)
            cleaned.append(str(lock_file))
        cdeps = p_dir / ".novium-cdeps.json"
        if cdeps.is_file():
            cdeps.unlink(missing_ok=True)
            cleaned.append(str(cdeps))
    else:
        if novium_dir.is_dir():
            for sub in novium_dir.iterdir():
                if sub.is_dir() and sub.name in ("packages", "models", "datasets", "crates", "python", "skills", "hardware"):
                    shutil.rmtree(sub, ignore_errors=True)
                    cleaned.append(str(sub))

    if cleaned:
        print(f"Cleaned {len(cleaned)} directory/file path(s):")
        for c in cleaned:
            print(f"  - {c}")
    else:
        print("Nothing to clean.")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    print(f"Updating dependencies for {m.name}...")
    pkg = getattr(args, "package", None)
    rc = execute_install(p_dir, registry_url=args.registry or "", package_spec=pkg,
                         allow_source=not getattr(args, "no_source", False),
                         jobs=int(getattr(args, "jobs", 8)))
    if rc == 0:
        try:
            from .smart import stamp_lockfile
            stamp_lockfile(p_dir)
        except Exception:
            pass
    return rc


def cmd_b(args: argparse.Namespace) -> int:
    from .actions import do_build
    from .selfupdate import maybe_self_update
    maybe_self_update(getattr(args, "registry", ""))
    return do_build(Path.cwd(), profile=getattr(args, "profile", "release"),
                    registry_url=getattr(args, "registry", "") or "",
                    no_sync=getattr(args, "no_sync", False))


def cmd_r(args: argparse.Namespace) -> int:
    from .actions import do_run
    from .selfupdate import maybe_self_update
    maybe_self_update(getattr(args, "registry", ""))
    rest = list(getattr(args, "extra", []) or [])
    no_sync = bool(getattr(args, "no_sync", False))
    # argparse.REMAINDER swallows flags placed after `r`; recover them.
    clean: list[str] = []
    for tok in rest:
        if tok == "--no-sync":
            no_sync = True
        elif tok == "--":
            continue
        else:
            clean.append(tok)
    return do_run(Path.cwd(), extra_args=clean,
                  registry_url=getattr(args, "registry", "") or "",
                  no_sync=no_sync)


def cmd_t(args: argparse.Namespace) -> int:
    args.tier = getattr(args, "tier", "quick")
    args.only = getattr(args, "only", "") or ""
    args.path = "."
    args.extra_args = getattr(args, "extra_args", "") or ""
    return cmd_stress(args)


def cmd_self_update(args: argparse.Namespace) -> int:
    from .selfupdate import do_self_update
    return do_self_update(getattr(args, "registry", "") or "")


def cmd_harden(args: argparse.Namespace) -> int:
    from .harden import harden_project, render_report
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    rep = harden_project(p_dir, registry_url=getattr(args, "registry", "") or "",
                         workspace_audit=not getattr(args, "no_workspace", False))
    print(render_report(rep))
    return 1 if rep.failed else 0


def cmd_lock(args: argparse.Namespace) -> int:
    """Deterministic lockfile utilities: verify integrity, print content hash."""
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    lock = Lockfile.load(p_dir)
    if lock is None:
        print("No lockfile found. Run `nupm i` first.", file=sys.stderr)
        return 1

    if args.action == "hash":
        print(lock.compute_content_hash())
        return 0

    if args.action == "show":
        print(f"lockfile: {len(lock.packages)} package(s), schema v{lock.version}")
        print(f"  platform:    {lock.platform}")
        print(f"  arch:        {lock.arch}")
        print(f"  python:      {lock.python}")
        print(f"  generatedAt: {lock.generated_at or '(none)'}")
        print(f"  contentHash: {lock.compute_content_hash()}")
        return 0

    # verify
    problems = lock.verify_checksums() + lock.verify_content_hash()
    if not problems:
        print(f"lock: OK ({len(lock.packages)} package(s), contentHash verified)")
        return 0
    print(f"lock: {len(problems)} problem(s):")
    for p in problems:
        print(f"  - {p}")
    return 1


def cmd_env(args: argparse.Namespace) -> int:
    """Isolated environment management: create / show / activate / clean."""
    from .env import EnvironmentManager

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    mgr = EnvironmentManager(p_dir)

    if args.action == "create":
        descriptor, written = mgr.create(venv=getattr(args, "venv", False),
                                         dry_run=getattr(args, "dry_run", False))
        if getattr(args, "dry_run", False):
            import json as _json
            print(_json.dumps(descriptor.to_dict(), indent=2, sort_keys=True))
            return 0
        print(f"Environment materialized at {mgr.env_dir}")
        print(f"  packages:   {len(descriptor.packages)}")
        print(f"  venv:       {descriptor.venv or '(none - use --venv)'}")
        for key, parts in descriptor.prepend.items():
            print(f"  prepend {key}: {len(parts)} path(s)")
        print("Activate with:")
        print(f"  PowerShell:  . {mgr.env_dir / 'activate.ps1'}")
        print(f"  bash:        . {mgr.env_dir / 'activate.sh'}")
        print(f"  cmd.exe:     {mgr.env_dir / 'activate.cmd'}")
        return 0

    if args.action == "show":
        d = mgr.load_descriptor()
        if not d:
            print("No environment. Run `nupm env create` first.", file=sys.stderr)
            return 1
        print(f"Environment for {d.get('project')} ({d.get('platform')}/{d.get('arch')})")
        print(f"  env_dir: {d.get('env_dir')}")
        print(f"  venv:    {d.get('venv') or '(none)'}")
        print(f"  set:     {', '.join(sorted((d.get('set') or {}).keys())) or '(none)'}")
        for key, parts in (d.get("prepend") or {}).items():
            print(f"  {key}:")
            for p in parts:
                print(f"    {p}")
        return 0

    if args.action == "activate":
        d = mgr.load_descriptor()
        if not d:
            print("No environment. Run `nupm env create` first.", file=sys.stderr)
            return 1
        print(f"Run one of the following to activate {d.get('project')}:")
        print(f"  PowerShell:  . {mgr.env_dir / 'activate.ps1'}")
        print(f"  bash:        . {mgr.env_dir / 'activate.sh'}")
        print(f"  cmd.exe:     {mgr.env_dir / 'activate.cmd'}")
        return 0

    if args.action == "clean":
        removed = mgr.clean()
        print("Environment removed." if removed else "No environment to remove.")
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nupm",
        description="Novium Universal Package Manager (NUPM) — Unified package and asset manager for the Novium stack.",
    )
    parser.add_argument("--registry", default="", help="Registry URL or local path override")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = subparsers.add_parser("init", help="Initialize a new novium.json manifest")
    p_init.add_argument("name", nargs="?", help="Package name")
    p_init.add_argument("--kind", choices=["lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware", "workspace"], default="lang")
    p_init.add_argument("--edition", default="2024")
    p_init.add_argument("--path", default=".")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    # add
    p_add = subparsers.add_parser("add", help="Add and install a dependency")
    p_add.add_argument("package", help="Package spec: [kind:]name[@version], e.g. cabi:runtime@1.0.0 or math@^1.0")
    p_add.add_argument("--no-source", action="store_true", help="Never build from source")
    p_add.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_add.set_defaults(func=cmd_add)

    # remove
    p_remove = subparsers.add_parser("remove", help="Remove a dependency")
    p_remove.add_argument("package", help="Package name to remove")
    p_remove.set_defaults(func=cmd_remove)

    # install / sync
    p_install = subparsers.add_parser("install", help="Install and resolve all dependencies")
    p_install.add_argument("--no-source", action="store_true", help="Never build from source")
    p_install.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_install.set_defaults(func=cmd_install)

    p_sync = subparsers.add_parser("sync", help="Synchronize dependencies with lockfile")
    p_sync.add_argument("--no-source", action="store_true", help="Never build from source")
    p_sync.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_sync.set_defaults(func=cmd_install)

    # update / upgrade
    p_update = subparsers.add_parser("update", help="Update dependencies to latest compatible versions")
    p_update.add_argument("package", nargs="?", help="Specific package to update")
    p_update.add_argument("--no-source", action="store_true", help="Never build from source")
    p_update.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_update.set_defaults(func=cmd_update)

    p_upgrade = subparsers.add_parser("upgrade", help="Alias for update")
    p_upgrade.add_argument("package", nargs="?", help="Specific package to update")
    p_upgrade.add_argument("--no-source", action="store_true", help="Never build from source")
    p_upgrade.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_upgrade.set_defaults(func=cmd_update)

    # list
    p_list = subparsers.add_parser("list", help="List installed packages")
    p_list.add_argument("--kind", help="Filter by package kind")
    p_list.set_defaults(func=cmd_list)

    # tree
    p_tree = subparsers.add_parser("tree", help="Display dependency tree")
    p_tree.set_defaults(func=cmd_tree)

    # why
    p_why = subparsers.add_parser("why", help="Explain why a package is in dependencies")
    p_why.add_argument("package", help="Package name")
    p_why.set_defaults(func=cmd_why)

    # outdated
    p_out = subparsers.add_parser("outdated", help="Show newer versions matching each requirement")
    p_out.set_defaults(func=cmd_outdated)

    # audit
    p_audit = subparsers.add_parser("audit", help="Audit manifest + lockfile coherence")
    p_audit.set_defaults(func=cmd_audit)

    # doctor
    p_doc = subparsers.add_parser("doctor", help="Check cache, registry, toolchains, workspace")
    p_doc.set_defaults(func=cmd_doctor)

    # verify
    p_verify = subparsers.add_parser("verify", help="Verify package installation and lockfile checksums")
    p_verify.set_defaults(func=cmd_verify)

    # clean
    p_clean = subparsers.add_parser("clean", help="Clean project .novium directory and artifacts")
    p_clean.add_argument("--all", action="store_true", help="Remove all .novium caches, lockfiles, and link maps")
    p_clean.set_defaults(func=cmd_clean)

    # info
    p_info = subparsers.add_parser("info", help="Show package details")
    p_info.add_argument("package", help="Package name")
    p_info.set_defaults(func=cmd_info)

    # pack
    p_pack = subparsers.add_parser("pack", help="Pack directory into .nupkg archive")
    p_pack.add_argument("path", nargs="?", default=".")
    p_pack.add_argument("--out", help="Output directory")
    p_pack.set_defaults(func=cmd_pack)

    # publish
    p_publish = subparsers.add_parser("publish", help="Publish package to registry")
    p_publish.add_argument("path", nargs="?", default=".")
    p_publish.set_defaults(func=cmd_publish)

    # cache
    p_cache = subparsers.add_parser("cache", help="Manage global package cache")
    p_cache.add_argument("action", choices=["list", "clean", "verify"])
    p_cache.add_argument("--kind", help="Filter by kind")
    p_cache.set_defaults(func=cmd_cache)

    # workspace
    p_ws = subparsers.add_parser("workspace", help="Multi-project workspace operations")
    p_ws.add_argument("action", choices=["status", "audit", "sync", "build"])
    p_ws.add_argument("--path", default=".")
    p_ws.add_argument("--profile", default="release")
    p_ws.set_defaults(func=cmd_workspace)

    # serve
    p_serve = subparsers.add_parser("serve", help="Start local HTTP package registry")
    p_serve.add_argument("--dir", help="Directory holding packages and registry.json")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8900)
    p_serve.set_defaults(func=cmd_serve)

    # export-c-deps
    p_cdeps = subparsers.add_parser("export-c-deps", help="Generate .novium-cdeps.json for C/C++ compiler")
    p_cdeps.set_defaults(func=cmd_export_cdeps)

    # manifest: validate / show the current project's novium.json
    p_man = subparsers.add_parser("manifest", help="Validate or print the project manifest")
    p_man.add_argument("--path", default=".")
    p_man.add_argument("--json", action="store_true", help="Print canonical manifest JSON")
    p_man.set_defaults(func=cmd_manifest)

    # stress: run the Universal Stress Framework for this project/workspace
    p_stress = subparsers.add_parser("stress", help="Run novium_stress for this project or workspace")
    p_stress.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_stress.add_argument("--only", default="", help="Comma-separated suite substrings (default: this project's suite)")
    p_stress.add_argument("--path", default=".", help="Project dir (default: cwd)")
    p_stress.add_argument("--changed", action="store_true",
                          help="Run only suites affected by working-tree changes (git; "
                               "projects without a repo are always included)")
    p_stress.add_argument("--base", default="", metavar="REF",
                          help="With --changed: diff against this git ref instead of the working tree")
    p_stress.add_argument("--reuse", default="", metavar="REPORT_JSON",
                          help="Carry suites not run now from a cached report ('auto' = newest "
                               "stress-*.json in <workspace>/stress-artifacts)")
    p_stress.add_argument("--extra-args", default="", help="Extra args appended to novium_stress")
    p_stress.set_defaults(func=cmd_stress)

    # --- tiny memorable commands: b / r / t / up / i ---
    p_b = subparsers.add_parser("b", help="Build current project (auto-syncs deps first)")
    p_b.add_argument("--profile", default="release", choices=["release", "debug"])
    p_b.add_argument("--no-sync", action="store_true")
    p_b.set_defaults(func=cmd_b)

    p_build = subparsers.add_parser("build", help="Alias for `b`")
    p_build.add_argument("--profile", default="release", choices=["release", "debug"])
    p_build.add_argument("--no-sync", action="store_true")
    p_build.set_defaults(func=cmd_b)

    p_r = subparsers.add_parser("r", help="Run current project (auto-syncs + builds if needed)")
    p_r.add_argument("extra", nargs=argparse.REMAINDER, help="Args passed to the app")
    p_r.add_argument("--no-sync", action="store_true")
    p_r.set_defaults(func=cmd_r)

    p_run = subparsers.add_parser("run", help="Alias for `r`")
    p_run.add_argument("extra", nargs=argparse.REMAINDER, help="Args passed to the app")
    p_run.add_argument("--no-sync", action="store_true")
    p_run.set_defaults(func=cmd_r)

    p_t = subparsers.add_parser("t", help="Test current project (nupm stress --tier quick)")
    p_t.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_t.add_argument("--only", default="")
    p_t.add_argument("--extra-args", default="")
    p_t.set_defaults(func=cmd_t)

    p_test = subparsers.add_parser("test", help="Alias for `t`")
    p_test.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_test.add_argument("--only", default="")
    p_test.add_argument("--extra-args", default="")
    p_test.set_defaults(func=cmd_t)

    p_i = subparsers.add_parser("i", help="Alias for install (sync deps)")
    p_i.add_argument("--no-source", action="store_true", help="Never build from source")
    p_i.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_i.set_defaults(func=cmd_install)

    p_up = subparsers.add_parser("up", help="Alias for update (new compatible deps)")
    p_up.add_argument("package", nargs="?")
    p_up.add_argument("--no-source", action="store_true", help="Never build from source")
    p_up.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_up.set_defaults(func=cmd_update)

    p_su = subparsers.add_parser("self-update", help="Update nupm itself from registry")
    p_su.set_defaults(func=cmd_self_update)
    p_su2 = subparsers.add_parser("up-self", help="Alias for self-update")
    p_su2.set_defaults(func=cmd_self_update)

    # harden: v1.0 security & consistency gate (alias h)
    p_hard = subparsers.add_parser("harden", help="Security & consistency gate (manifest, lockfile, commands, cache)")
    p_hard.add_argument("--path", default=".")
    p_hard.add_argument("--no-workspace", action="store_true", help="Skip workspace audit findings")
    p_hard.set_defaults(func=cmd_harden)
    p_h = subparsers.add_parser("h", help="Alias for harden")
    p_h.add_argument("--path", default=".")
    p_h.add_argument("--no-workspace", action="store_true")
    p_h.set_defaults(func=cmd_harden)

    # lock: deterministic lockfile integrity (contentHash + checksums)
    p_lock = subparsers.add_parser("lock", help="Deterministic lockfile utilities")
    p_lock.add_argument("action", choices=["verify", "hash", "show"])
    p_lock.add_argument("--path", default=".")
    p_lock.set_defaults(func=cmd_lock)

    # env: isolated environment management (venv + activation scripts)
    p_env = subparsers.add_parser("env", help="Isolated environment management")
    p_env.add_argument("action", choices=["create", "show", "activate", "clean"])
    p_env.add_argument("--path", default=".")
    p_env.add_argument("--venv", action="store_true", help="Also create a Python virtualenv")
    p_env.add_argument("--dry-run", action="store_true", help="Print descriptor without writing")
    p_env.set_defaults(func=cmd_env)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nnupm: interrupted", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"nupm: error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
