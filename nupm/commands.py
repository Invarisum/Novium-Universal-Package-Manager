"""Per-subcommand handlers for the NUPM CLI.

Each ``cmd_*`` function executes one subcommand; ``nupm.cli`` wires them to
argparse and ``nupm.install`` provides the resolution/install engine.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from .argflags import (  # noqa: F401  (re-exported for legacy callers)
    _add_common_install_flags,
    _add_frozen_flag,
    _add_signature_flags,
)

#: Novium ecosystem shortcut install specs -> (kind, project directory name).
#: Resolved straight from sibling workspace projects instead of the remote
#: registry, using the correct domain handler (skill / dataset).
_NOVIUM_ECOSYSTEM_SPECS: dict[str, tuple[str, str]] = {
    "agent-skill": ("skill", "Novium Agent skill"),
    "dataset-compiler": ("dataset", "Novium Dataset compiler"),
    # meta-spec: installs both agent-skill and dataset-compiler together
    "agent-improve": ("meta", "agent-improve"),
}

# Heavy collaborators are resolved on first use (PEP 562) instead of at import
# time. There is no runtime module-level use of any of these names (the only
# annotation, ``tuple[int, SemVer]``, is postponed), so every command now pays
# only for the modules it actually touches.
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "PackageCache": (".cache", "PackageCache"),
    "EnvironmentManager": (".env", "EnvironmentManager"),
    "get_handler": (".handlers", "get_handler"),
    "_apply_dependency": (".install", "_apply_dependency"),
    "_load_registry_index": (".install", "_load_registry_index"),
    "_materialize_environment": (".install", "_materialize_environment"),
    "execute_install": (".install", "execute_install"),
    "parse_package_spec": (".install", "parse_package_spec"),
    "cancel_job": (".jobs", "cancel_job"),
    "get_job": (".jobs", "get_job"),
    "list_jobs": (".jobs", "list_jobs"),
    "LockEntry": (".lockfile", "LockEntry"),
    "Lockfile": (".lockfile", "Lockfile"),
    "NoviumManifest": (".manifest", "NoviumManifest"),
    "SemVer": (".manifest", "SemVer"),
    "BUILTIN_PROFILES": (".profiles", "BUILTIN_PROFILES"),
    "filter_for_platform": (".profiles", "filter_for_platform"),
    "format_profile_table": (".profiles", "format_profile_table"),
    "get_host_platform": (".profiles", "get_host_platform"),
    "get_profile": (".profiles", "get_profile"),
    "profile_names": (".profiles", "profile_names"),
    "list_sources": (".register", "list_sources"),
    "register_source": (".register", "register_source"),
    "remove_source": (".register", "remove_source"),
    "sync_sources": (".register", "sync_sources"),
    "PackageRegistry": (".registry", "PackageRegistry"),
    "RegistrySignatureError": (".registry", "RegistrySignatureError"),
    "ResolvedNode": (".resolver", "ResolvedNode"),
    "safe_join": (".security", "safe_join"),
    "random_joke": (".troll", "random_joke"),
    "trollify": (".troll", "trollify"),
    "WorkspaceManager": (".workspace", "WorkspaceManager"),
}


def __getattr__(name: str):
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(target[0], __name__.rpartition(".")[0]), target[1])
    globals()[name] = value
    return value


def _ensure_globals(names) -> None:
    """Resolve only the lazy names a handler actually references."""
    if not names:
        return
    from importlib import import_module

    for name in names:
        if name in _LAZY_IMPORTS and name not in globals():
            module, attr = _LAZY_IMPORTS[name]
            globals()[name] = getattr(import_module(module, "nupm"), attr)


def _ensure_handler_globals(func) -> None:
    """Bind lazy globals for ``func`` and module-level helpers it calls.

    Bare name lookups inside functions bypass PEP 562. Walking ``co_names``
    keeps the import fine-grained: a `list` command never loads the install
    engine, while `install` loads only what its call graph touches.
    """
    import types

    seen: set[int] = set()

    def visit(fn) -> None:
        code = getattr(fn, "__code__", None)
        if code is None or id(code) in seen:
            return
        seen.add(id(code))
        _ensure_globals(code.co_names)
        for name in code.co_names:
            value = globals().get(name)
            if isinstance(value, types.FunctionType) and value.__module__ == __name__:
                visit(value)
        wrapped = getattr(fn, "__wrapped__", None)
        if wrapped is not None:
            visit(wrapped)

    visit(func)


def cmd_devtools(args: argparse.Namespace) -> int:
    """Install llama.cpp and the developer toolchain with component progress."""
    from . import components, theme, ux

    approved = bool(getattr(args, "yes", False) or ux.flag("yes"))
    if not approved and sys.stdin.isatty():
        print("nupm dev-tools installs llama.cpp and the Rust toolchain components.")
        print(theme.tip("Pass --yes to skip this prompt."))
        if not ux.confirm("Continue"):
            return 1
    offline = bool(getattr(args, "offline", False)) or components._offline()
    items = components.components_for_devtools(offline=offline)
    if not items:
        return 1
    if bool(getattr(args, "dry_run", False)):
        print("[dry-run] would install dev-tools components:")
        for item in items:
            print(f"  - {getattr(item, 'name', item)}")
        return 0
    print("info: profile set to default")
    print("info: default host triple is " + components._rust_target())
    print("info: verifying registry and filling internal mirrors")
    return components.install_components(
        items, jobs=int(getattr(args, "jobs", 4)), offline=offline)


def cmd_joke(args: argparse.Namespace) -> int:
    """Print a package-manager-themed joke."""
    from .troll import joke_command
    return joke_command(args)


def cmd_bored(args: argparse.Namespace) -> int:
    """Print a random offline boredom-killer."""
    from .troll import bored_command
    return bored_command(args)


def cmd_quests(args: argparse.Namespace) -> int:
    """Show today's quests, streak and achievements."""
    from . import quests
    from .progress import bar

    if getattr(args, "dry_run", False):
        print("[dry-run] would show today's quests, streak and achievements")
        return 0
    data = quests.summary()
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, sort_keys=True))
        return 0
    if getattr(args, "achievements", False):
        for ach in quests.achievements(quests.read_state()):
            mark = "*" if ach["unlocked"] else "-"
            print(f"{mark} {ach['name']} - {ach['description']} "
                  f"({ach['progress']}/{ach['target']})")
        return 0
    print(f"Today's quests ({data['date']}) - "
          f"streak: {data['streak']} day(s)")
    pct = data["exp_in_level"] / data["exp_per_level"] * 100
    print(f"Level {data['level']} - {data['exp']} EXP total")
    print(f"  {bar(pct)} {data['exp_in_level']}/{data['exp_per_level']} "
          f"EXP to level {data['level'] + 1}")
    for quest in data["quests"]:
        mark = "[x]" if quest["done"] else "[ ]"
        line = (f"  {mark} {quest['title']} "
                f"(progress {quest['progress']}/{quest['target']})")
        if not quest["done"]:
            line += f" - {quest['command']}"
        print(line)
    print(f"Achievements: {data['achievements_unlocked']}/"
          f"{data['achievements_total']} unlocked "
          f"- nupm quests --achievements")
    print(f"Suggested next: {data['suggested_next']}")
    return 0


def cmd_holiday(args: argparse.Namespace) -> int:
    """Holiday-week specials: unlocked only during that holiday's week."""
    from . import holidays

    if getattr(args, "dry_run", False):
        print("[dry-run] would show the holiday special")
        return 0
    today_d = holidays.today()
    json_out = bool(getattr(args, "json", False))
    if getattr(args, "holiday_list", False):
        rows = sorted(holidays.upcoming(today_d),
                      key=lambda r: (r["date"] is None, r["date"] or ""))
        if json_out:
            print(json.dumps({"today": today_d.isoformat(), "holidays": rows},
                             indent=2, sort_keys=True))
        else:
            for row in rows:
                print(f"  {row['id']:<15} {row['name']:<32} "
                      f"{row['date'] or 'unlisted':<12} {row['status']}")
        return 0
    target = (getattr(args, "holiday", "") or "").strip().lower()
    if target and target not in holidays.META:
        print(f"nupm holiday: unknown holiday '{target}'", file=sys.stderr)
        print("Run nupm holiday --list to see every holiday.", file=sys.stderr)
        return 2
    active = holidays.active_holiday(today_d, ignore_optout=True)
    unlocked = False
    shown_id = target or None
    shown_date: Any = None
    if target:
        obs = holidays.observance_for(target, today_d)
        if obs is None:
            lines = [f"{holidays.META[target][0]} dates are only listed "
                     f"for 2024-2035."]
        else:
            shown_date = obs["date"].isoformat()
            start, end = holidays.week_bounds(obs["date"])
            unlocked = start <= today_d <= end
            if unlocked:
                lines = [holidays.greeting_for(obs),
                         *holidays.special_lines(target, today_d)]
            elif today_d < start:
                lines = [f"{obs['name']} is on {obs['date'].isoformat()}; its "
                         f"week starts in {(start - today_d).days} day(s) "
                         f"({start.isoformat()}). "
                         f"Come back then: nupm holiday {target}"]
            else:
                lines = [f"{obs['name']} is on {obs['date'].isoformat()}; its "
                         f"week ended {(today_d - end).days} day(s) ago "
                         f"({end.isoformat()}). "
                         f"Come back next year: nupm holiday {target}"]
    elif active:
        unlocked = True
        shown_id = active["id"]
        shown_date = active["date"].isoformat()
        lines = [holidays.greeting_for(active),
                 *holidays.special_lines(active["id"], today_d)]
    else:
        nxt = min((r for r in holidays.upcoming(today_d) if r["date"]),
                  key=lambda r: r["date"])
        shown_id, shown_date = nxt["id"], nxt["date"]
        lines = [f"No holiday this week. Next up: {nxt['name']} on "
                 f"{nxt['date']} - run `nupm holiday {nxt['id']}` during its week."]
    mariah = holidays.mariah_thaw(today_d)
    if mariah:
        lines.insert(0, mariah)
    if json_out:
        print(json.dumps({"today": today_d.isoformat(), "holiday": shown_id,
                          "date": shown_date, "unlocked": unlocked,
                          "lines": lines}, indent=2, sort_keys=True))
    else:
        for line in lines:
            print(line)
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    """Print the single best next command for this project."""
    from . import quests

    if getattr(args, "dry_run", False):
        print("[dry-run] would suggest the next command")
        return 0
    print(quests.suggest_next())
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.path or ".").resolve()
    manifest_file = dest / "novium.json"
    if manifest_file.exists() and not args.force:
        print(f"Error: {manifest_file} already exists. Use --force to overwrite.", file=sys.stderr)
        return 1

    name = args.name or dest.name.lower().replace(" ", "-")
    kind = args.kind or "lang"

    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would create {manifest_file} "
              f"(name={name}, kind={kind}, edition={args.edition or '2024'})")
        return 0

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


def cmd_job(args: argparse.Namespace) -> int:
    """Manage background jobs: list, status, cancel."""
    action = args.action
    if action == "list":
        jobs = list_jobs()
        if getattr(args, "json", False):
            print(json.dumps({"jobs": jobs}, indent=2, sort_keys=True))
            return 0
        if not jobs:
            print("No background jobs.")
            return 0
        print(f"{'ID':<38} {'STATUS':<10} {'COMMAND':<15} {'CREATED'}")
        print("-" * 80)
        for j in jobs:
            created = (j.get("created") or "")[:19]
            print(f"{j['id']:<38} {j['status']:<10} {j['command']:<15} {created}")
        return 0

    if action == "status":
        job_id = args.id or ""
        if not job_id:
            print("nupm job status: job id required", file=sys.stderr)
            return 2
        job = get_job(job_id)
        if job is None:
            print(f"nupm job status: job {job_id} not found", file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps(job, indent=2, sort_keys=True))
            return 0
        print(f"Job: {job['id']}")
        print(f"  Command: {job['command']}")
        print(f"  Status:  {job['status']}")
        print(f"  Created: {job.get('created', '-')}")
        print(f"  Started: {job.get('started', '-')}")
        print(f"  Finished: {job.get('finished', '-')}")
        print(f"  Progress: {job.get('progress', 0)}%")
        if job.get("error"):
            print(f"  Error: {job['error']}")
        if job.get("result"):
            print(f"  Result: {job['result']}")
        return 0

    if action == "cancel":
        job_id = args.id or ""
        if not job_id:
            print("nupm job cancel: job id required", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would cancel job {job_id}")
            return 0
        if cancel_job(job_id):
            print(f"Job {job_id} cancelled.")
            return 0
        print(f"nupm job cancel: job {job_id} not found or not queued", file=sys.stderr)
        return 1

    print(f"nupm job: unknown action {action}", file=sys.stderr)
    return 2


def _signature_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    """Supply-chain flags shared by all install-family commands."""
    return {
        "require_signature": bool(getattr(args, "require_signature", False)),
        "publisher_key": getattr(args, "publisher_key", "") or "",
    }


def _install_flags(args: argparse.Namespace) -> dict[str, Any]:
    """Runtime + supply-chain flags shared by all install-family commands."""
    return {
        "allow_source": not getattr(args, "no_source", False),
        "jobs": int(getattr(args, "jobs", 8)),
        "dry_run": bool(getattr(args, "dry_run", False)),
        "json_out": bool(getattr(args, "json", False)),
        "frozen": bool(getattr(args, "frozen", False)),
        "offline": bool(getattr(args, "offline", False)),
        "auto_install": bool(getattr(args, "yes", False)),
        "interactive": bool(getattr(args, "interactive", False)),
        "missing_only": bool(getattr(args, "missing_only", False)),
        "install_to": getattr(args, "to", "") or "",
        "from_file": getattr(args, "from_file", "") or "",
        "reinstall": bool(getattr(args, "reinstall", False)),
        "target": getattr(args, "target", "") or "",
        **_signature_kwargs(args),
    }


def cmd_add(args: argparse.Namespace) -> int:
    import json as _json
    flags = _install_flags(args)
    flags["editable"] = bool(getattr(args, "editable", False))
    from_file = flags.pop("from_file", "")
    json_out = bool(getattr(args, "json", False))

    # --dev / --usual: tag the added package with a profile so it persists.
    dev = bool(getattr(args, "dev", False))
    usual = bool(getattr(args, "usual", False))
    if dev and usual:
        if json_out:
            print(_json.dumps({"ok": False, "action": "add", "error": "--dev and --usual are mutually exclusive"}))
        else:
            print("nupm add: --dev and --usual are mutually exclusive; pick one.",
                  file=sys.stderr)
        return 1
    profile = "dev" if dev else ("usual" if usual else None)

    if from_file:
        # Install multiple specs from a file, one per line.
        specs: list[str] = []
        try:
            with open(from_file, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        specs.append(line)
        except OSError as exc:
            if json_out:
                print(_json.dumps({"ok": False, "action": "add", "error": f"cannot read {from_file}: {exc}"}))
            else:
                print(f"nupm add: cannot read {from_file}: {exc}", file=sys.stderr)
            return 1
        if not specs:
            if json_out:
                print(_json.dumps({"ok": False, "action": "add", "error": f"no package specs found in {from_file}"}))
            else:
                print(f"nupm add: no package specs found in {from_file}.",
                      file=sys.stderr)
            return 1
        rc = 0
        p_dir = Path.cwd()
        m = NoviumManifest.load(p_dir)
        results = []
        for spec in specs:
            if not json_out:
                print(f"nupm add: {spec}")
            spec_rc = execute_install(Path.cwd(), registry_url=args.registry or "",
                                      package_spec=spec, **flags)
            if spec_rc != 0:
                rc = spec_rc
                results.append({"spec": spec, "ok": False})
                continue
            results.append({"spec": spec, "ok": True})
            # Tag the just-added package with the profile.
            if profile:
                name, _, _ = parse_package_spec(spec)
                m.profile_dependencies[name] = profile
        if profile:
            m.save(p_dir)
            if not json_out:
                print(f"nupm add: tagged {len(specs)} package(s) with '{profile}' profile.")
        if json_out and not flags["dry_run"]:
            print(_json.dumps({"ok": rc == 0, "action": "add", "results": results,
                               "profile": profile}))
        return rc
    # Install the single package, then tag it with the profile after success
    # (execute_install reloads the manifest from disk, so tagging must happen
    #  after the install to avoid being overwritten).
    rc = execute_install(Path.cwd(), registry_url=args.registry or "",
                         package_spec=args.package, **flags)
    if rc == 0 and profile:
        name, _, _ = parse_package_spec(args.package)
        m = NoviumManifest.load(Path.cwd())
        m.profile_dependencies[name] = profile
        m.save(Path.cwd())
        if not json_out:
            print(f"nupm add: tagged '{args.package}' with '{profile}' profile.")
    if json_out and not flags["dry_run"]:
        name, _, _ = parse_package_spec(args.package)
        print(_json.dumps({"ok": rc == 0, "action": "add", "package": name,
                           "profile": profile}))
    return rc


def cmd_remove(args: argparse.Namespace) -> int:
    import json as _json
    if getattr(args, "via", ""):
        return _delegate_backend(args, "remove", [args.package])
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    name = args.package
    background = bool(getattr(args, "background", False))
    json_out = bool(getattr(args, "json", False))
    flags = _install_flags(args)
    flags.pop("from_file", None)

    if background:
        from .jobs import create_job
        job_id = create_job("remove", {
            "project_dir": str(p_dir),
            "registry_url": args.registry or "",
            "package": name,
            "dry_run": bool(getattr(args, "dry_run", False)),
            "json_out": bool(getattr(args, "json", False)),
        })
        if json_out:
            print(_json.dumps({"ok": True, "action": "remove", "background": True,
                               "job_id": job_id, "package": name}))
        else:
            print(f"Background job queued: {job_id}")
            print(f"  Run `nupm job status {job_id}` to check progress.")
        return 0

    if name in m.dependencies:
        del m.dependencies[name]
    m.c_dependencies = [c for c in m.c_dependencies if c.get("name") != name]
    m.model_dependencies = [x for x in m.model_dependencies if x.get("name") != name]
    m.dataset_dependencies = [x for x in m.dataset_dependencies if x.get("name") != name]
    if name in m.python_dependencies:
        del m.python_dependencies[name]
    if name in m.crate_dependencies:
        del m.crate_dependencies[name]
    m.skill_dependencies = [x for x in m.skill_dependencies if x.get("name") != name]
    m.hardware_profiles = [x for x in m.hardware_profiles if x.get("name") != name]
    m.profile_dependencies.pop(name, None)

    if getattr(args, "dry_run", False):
        if json_out:
            print(_json.dumps({"ok": True, "action": "remove", "dry_run": True,
                               "package": name}))
        else:
            print(f"[dry-run] would remove dependency '{name}'.")
    else:
        m.save(p_dir)
        if not json_out:
            print(f"Removed dependency '{name}'. Updating packages...")
    rc = execute_install(p_dir, registry_url=args.registry or "",
                         **flags)
    if json_out and not flags["dry_run"]:
        print(_json.dumps({"ok": rc == 0, "action": "remove", "package": name}))
    return rc


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove a package from the project store without touching the manifest.

    Unlike `nupm remove`, this does not edit novium.json or re-resolve the
    dependency graph. It simply removes the installed package tree from
    .novium/packages/ and removes the entry from novium.lock.json.
    """
    import json as _json

    from .lockfile import Lockfile

    p_dir = Path.cwd()
    name = args.package
    kind = getattr(args, "kind", "lang")
    json_out = bool(getattr(args, "json", False))
    dry_run = bool(getattr(args, "dry_run", False))

    def _fail(message: str, hint: str = "") -> int:
        if json_out:
            payload = {"ok": False, "action": "uninstall", "package": name,
                       "kind": kind, "error": message}
            if hint:
                payload["hint"] = hint
            print(_json.dumps(payload, sort_keys=True))
        else:
            print(message, file=sys.stderr)
            if hint:
                print(hint, file=sys.stderr)
        return 1

    lock = Lockfile.load(p_dir)
    if lock is None or not lock.packages:
        return _fail("No lockfile found. Run `nupm install` first.")

    # Find the locked entry (keyed by kind:name)
    key = f"{kind}:{name}"
    if key not in lock.packages:
        # Try plain name fallback (v1 lockfiles)
        for k, entry in lock.packages.items():
            if entry.name == name:
                key = k
                break
        else:
            return _fail(
                f"Package '{name}' (kind={kind}) not found in lockfile.",
                trollify("It's probably just hiding from you."),
            )

    entry = lock.packages[key]
    cache = PackageCache()

    # Locate the project-store copy (never touched during --dry-run).
    store_dir = cache.package_path(entry.name, entry.version, entry.kind)
    store_exists = store_dir.is_dir()

    if dry_run:
        if json_out:
            print(_json.dumps({
                "ok": True, "action": "uninstall", "dry_run": True,
                "package": entry.name, "kind": entry.kind,
                "version": str(entry.version), "removed": False,
                "would_remove": store_exists, "store": str(store_dir),
            }, sort_keys=True))
        else:
            print(f"[dry-run] would uninstall [{entry.kind}] "
                  f"{entry.name}@{entry.version}.")
            if store_exists:
                print(f"  store:    {store_dir} (would be removed)")
            else:
                print(f"  store:    {store_dir} (already absent)")
            print(f"  lockfile: remove {key} from {p_dir / 'novium.lock.json'}")
            print("Dry run: no changes made.")
        return 0

    removed = False
    if store_exists:
        import shutil as _shutil
        _shutil.rmtree(store_dir, ignore_errors=True)
        removed = True

    # Remove from lockfile
    del lock.packages[key]
    lock.save(p_dir)

    if json_out:
        print(_json.dumps({
            "ok": True, "action": "uninstall", "package": entry.name,
            "kind": entry.kind, "version": str(entry.version),
            "removed": removed,
        }, sort_keys=True))
    elif removed:
        print(f"Uninstalled [{entry.kind}] {entry.name}@{entry.version}.")
    else:
        print(f"Package [{entry.kind}] {entry.name}@{entry.version} was not "
              f"installed; removed from lockfile.")
    return 0


def cmd_reinstall(args: argparse.Namespace) -> int:
    """Reinstall all locked packages, forcing re-download and re-build.

    Evicts every cached package from the local cache so nothing is reused,
    then runs a normal install to restore the project from the lockfile.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    lock = Lockfile.load(p_dir)
    if lock is None or not lock.packages:
        print("No lockfile found. Run `nupm install` first.", file=sys.stderr)
        return 1

    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would evict and reinstall {len(lock.packages)} "
              f"locked package(s) from {p_dir}")
        return 0

    print(f"nupm reinstall: evicting {len(lock.packages)} cached package(s)...")
    cache = PackageCache()
    for name, entry in lock.packages.items():
        try:
            pkg_dir = cache.package_path(entry.name, entry.version, entry.kind)
            if pkg_dir.is_dir():
                shutil.rmtree(pkg_dir, ignore_errors=True)
                print(f"  evicted [{entry.kind}] {name}@{entry.version}")
        except Exception:
            pass

    print("nupm reinstall: re-installing from lockfile...")
    flags = _install_flags(args)
    flags.pop("from_file", None)
    flags["reinstall"] = True
    return execute_install(p_dir, registry_url=args.registry or "", **flags)


def cmd_repair(args: argparse.Namespace) -> int:
    """Repair broken or missing package installations.

    Verifies every locked package's presence and checksum, reinstalls only
    the missing or corrupt ones (surgical repair), then re-materializes the
    environment. Nothing is removed from the manifest or lockfile — this
    only restores what should already be there.

    With --check, only reports broken packages and exits non-zero if any
    are found (useful in CI). With --yes, applies repairs without prompting.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    auto = bool(getattr(args, "yes", False))
    skip_verify = bool(getattr(args, "no_verify", False))
    check_only = bool(getattr(args, "check", False))
    flags = _install_flags(args)
    flags.pop("from_file", None)

    lock = Lockfile.load(p_dir)
    if lock is None or not lock.packages:
        print("No lockfile found. Run `nupm install` first.", file=sys.stderr)
        return 1

    cache = PackageCache()
    missing: list[str] = []
    corrupt: list[str] = []
    ok: list[str] = []

    for key, entry in sorted(lock.packages.items()):
        pkg_dir = cache.package_path(entry.name, entry.version, entry.kind)
        if not pkg_dir.is_dir():
            missing.append(key)
            continue
        if not skip_verify:
            meta_file = pkg_dir / ".novium-package.json"
            recorded = ""
            if meta_file.is_file():
                try:
                    recorded = str(json.loads(
                        meta_file.read_text(encoding="utf-8")).get("checksum", ""))
                except Exception:
                    recorded = ""
            if recorded and recorded not in ("", "editable-local", "local-dev"):
                # Verify the content hash of the installed package tree.
                from .cas import hash_tree
                try:
                    current = hash_tree(pkg_dir)
                    if current != recorded:
                        corrupt.append(key)
                        continue
                except Exception:
                    # If we cannot hash, treat as intact rather than blocking.
                    pass
            ok.append(key)
        else:
            ok.append(key)

    broken = missing + corrupt
    if broken:
        print(f"nupm repair: {len(missing)} missing, {len(corrupt)} corrupt, "
              f"{len(ok)} intact out of {len(lock.packages)} locked package(s).")
        for m_ in missing:
            print(f"  [missing] {m_}")
        for c_ in corrupt:
            print(f"  [corrupt] {c_}")
    else:
        print(f"nupm repair: all {len(ok)} locked package(s) intact.")

    if check_only:
        return 1 if broken else 0

    if bool(getattr(args, "dry_run", False)):
        preview = ", ".join(broken) if broken else "(nothing broken)"
        print(f"[dry-run] would repair {len(broken)} package(s): {preview}")
        return 0

    if broken and not auto:
        if not sys.stdin.isatty():
            print("nupm repair: non-interactive; pass --yes to apply.",
                  file=sys.stderr)
            return 1
        from . import ux

        if not ux.confirm("Reinstall missing/corrupt packages"):
            print("nupm repair: aborted.")
            return 0

    # Surgical repair: reinstall only the broken packages, not everything.
    if broken:
        print(f"nupm repair: repairing {len(broken)} package(s)...")
        for i, key in enumerate(broken, 1):
            # key is "kind:name" e.g. "lang:rust"
            kind, name = key.split(":", 1) if ":" in key else ("lang", key)
            entry = lock.packages[key]
            print(f"  [{i}/{len(broken)}] repairing {key}@{entry.version}...")
            try:
                pkg_dir = cache.package_path(entry.name, entry.version, entry.kind)
                if pkg_dir.is_dir():
                    shutil.rmtree(pkg_dir, ignore_errors=True)
            except Exception:
                pass
            rc = execute_install(
                p_dir, registry_url=args.registry or "",
                package_spec=f"{kind}:{name}@{entry.version}",
                **flags,
            )
            if rc != 0:
                print(f"  [!] failed to repair {key} (rc={rc})", file=sys.stderr)
                return rc
        print(f"nupm repair: repaired {len(broken)} package(s).")

    try:
        _materialize_environment(p_dir,
                                 json_out=bool(getattr(args, "json", False)))
    except Exception as exc:  # pragma: no cover - defensive
        print(f"warning: could not materialize environment: {exc}",
              file=sys.stderr)
    print("nupm repair: complete - environment refreshed.")
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    """Manage named package profiles: list, show, remove.

    Built-in profiles (dev, usual) cannot be removed. Custom profiles can be
    declared in novium.json under the "profiles" key or globally in
    ~/.novium/profiles.json.
    """
    action = args.action
    platform = getattr(args, "platform", "") or None
    if platform is None:
        platform = get_host_platform()

    if action == "list":
        names = profile_names()
        if not names:
            print("No profiles available.")
            return 0
        print("Available profiles:")
        for name in sorted(names):
            pkgs = get_profile(name)
            applicable = filter_for_platform(pkgs, platform)
            skipped = len(pkgs) - len(applicable)
            marker = " (built-in)" if name in BUILTIN_PROFILES else " (custom)"
            print(f"  {name}{marker}: {len(applicable)} package(s)"
                  + (f" ({skipped} skipped on {platform})" if skipped else ""))
        return 0

    if action == "show":
        name = args.name
        if not name:
            print("nupm profile show: profile name required.",
                  file=sys.stderr)
            return 2
        pkgs = get_profile(name)
        if not pkgs:
            print(f"nupm profile show: profile '{name}' not found.",
                  file=sys.stderr)
            print(f"Available profiles: {', '.join(profile_names())}",
                  file=sys.stderr)
            return 1
        print(f"Profile: {name} ({'built-in' if name in BUILTIN_PROFILES else 'custom'})")
        print(format_profile_table(pkgs, platform))
        return 0

    if action == "remove":
        name = args.name
        if not name:
            print("nupm profile remove: profile name required.",
                  file=sys.stderr)
            return 2
        if name in BUILTIN_PROFILES:
            print(f"nupm profile remove: cannot remove built-in profile '{name}'.",
                  file=sys.stderr)
            return 1
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would remove custom profile '{name}'")
            return 0
        import contextlib

        from .filelog import snapshot
        from .profiles import GLOBAL_PROFILES_FILE

        with contextlib.suppress(Exception):
            snapshot(GLOBAL_PROFILES_FILE, command="profile.remove")
        removed = False
        # Remove from project novium.json.
        try:
            p_dir = Path.cwd()
            m = NoviumManifest.load(p_dir)
            if name in (m.profiles or {}):
                del m.profiles[name]
                m.save(p_dir)
                print(f"nupm profile: removed custom profile '{name}' from novium.json.")
                removed = True
        except Exception:
            pass
        # Remove from global profiles file.
        try:
            from .profiles import GLOBAL_PROFILES_FILE
            if GLOBAL_PROFILES_FILE.is_file():
                data = json.loads(GLOBAL_PROFILES_FILE.read_text(encoding="utf-8")) or {}
                if name in data:
                    del data[name]
                    GLOBAL_PROFILES_FILE.parent.mkdir(parents=True, exist_ok=True)
                    GLOBAL_PROFILES_FILE.write_text(
                        json.dumps(data, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
                    print(f"nupm profile: removed custom profile '{name}' from "
                          f"global profiles file.")
                    removed = True
        except Exception:
            pass
        if not removed:
            print(f"nupm profile remove: profile '{name}' not found.",
                  file=sys.stderr)
            return 1
        return 0

    print(f"nupm profile: unknown action '{action}'.", file=sys.stderr)
    return 2


BUNDLE_DIR_NAME = "bundles"


def _bundle_dir(project_dir: Path) -> Path:
    return project_dir / ".novium" / BUNDLE_DIR_NAME


def _bundle_path(project_dir: Path, name: str) -> Path:
    return _bundle_dir(project_dir) / f"{name}.json"


def _load_bundle(project_dir: Path, name: str) -> dict[str, Any] | None:
    path = _bundle_path(project_dir, name)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_bundle(project_dir: Path, name: str, data: dict[str, Any]) -> Path:
    bdir = _bundle_dir(project_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    path = bdir / f"{name}.json"
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    return path


def cmd_bundle(args: argparse.Namespace) -> int:
    """Manage named bundles: groups of packages installed together.

    Bundles are stored in ``.novium/bundles/<name>.json`` and can contain any
    package spec, including URLs.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    action = args.action

    if action == "create":
        name = args.name
        specs = list(args.specs or [])
        if not specs:
            print("nupm bundle create: at least one package spec is required",
                  file=sys.stderr)
            return 2
        existing = _load_bundle(p_dir, name)
        if existing and not getattr(args, "force", False):
            print(f"nupm bundle create: bundle '{name}' already exists. "
                  f"Use --force to overwrite.", file=sys.stderr)
            return 1
        data = {
            "name": name,
            "packages": specs,
        }
        try:
            import datetime
            data["created_at"] = datetime.datetime.now(
                datetime.timezone.utc).isoformat()
        except Exception:
            pass
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would create bundle '{name}' with "
                  f"{len(specs)} package(s)")
            return 0
        from .filelog import snapshot

        snapshot(_bundle_path(p_dir, name), command="bundle.create")
        _save_bundle(p_dir, name, data)
        print(f"nupm bundle: created '{name}' with {len(specs)} package(s):")
        for s in specs:
            print(f"  - {s}")
        return 0

    if action == "list":
        bdir = _bundle_dir(p_dir)
        if not bdir.is_dir():
            print("No bundles found.")
            return 0
        bundles = sorted(bdir.glob("*.json"))
        if not bundles:
            print("No bundles found.")
            return 0
        print(f"Bundles in {bdir}:")
        for path in bundles:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                pkgs = data.get("packages", [])
                print(f"  {path.stem}: {len(pkgs)} package(s)")
                for s in pkgs[:5]:
                    print(f"    - {s}")
                if len(pkgs) > 5:
                    print(f"    ... and {len(pkgs) - 5} more")
            except Exception:
                print(f"  {path.stem}: (unreadable)")
        return 0

    if action == "install":
        name = args.name
        bundle_data = _load_bundle(p_dir, name)
        if bundle_data is None:
            print(f"nupm bundle install: bundle '{name}' not found. "
                  f"Run `nupm bundle list` to see available bundles.",
                  file=sys.stderr)
            return 1
        specs = bundle_data.get("packages", [])
        if not specs:
            print(f"nupm bundle install: bundle '{name}' is empty.")
            return 0
        print(f"nupm bundle install: installing {len(specs)} package(s) "
              f"from bundle '{name}'...")
        flags = _install_flags(args)
        flags.pop("from_file", None)
        rc = 0
        for spec in specs:
            print(f"nupm bundle: {spec}")
            spec_rc = execute_install(
                p_dir, registry_url=args.registry or "",
                package_spec=spec, **flags)
            if spec_rc != 0:
                rc = spec_rc
                print(f"nupm bundle: {spec} failed (rc={spec_rc})",
                      file=sys.stderr)
        if rc == 0:
            print(f"nupm bundle install: bundle '{name}' installed successfully.")
        else:
            print(f"nupm bundle install: bundle '{name}' completed with errors.",
                  file=sys.stderr)
        return rc

    if action == "remove":
        name = args.name
        path = _bundle_path(p_dir, name)
        if not path.is_file():
            print(f"nupm bundle remove: bundle '{name}' not found.",
                  file=sys.stderr)
            return 1
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would remove bundle '{name}' ({path})")
            return 0
        from .filelog import snapshot

        snapshot(path, command="bundle.remove")
        if not getattr(args, "yes", False):
            if not sys.stdin.isatty():
                print("nupm bundle remove: non-interactive; pass --yes.",
                      file=sys.stderr)
                return 1
            from . import ux

            if not ux.confirm(f"Remove bundle '{name}'"):
                print("nupm bundle remove: aborted.")
                return 1
        path.unlink()
        print(f"nupm bundle: removed '{name}'.")
        return 0

    print(f"nupm bundle: unknown action '{action}'.", file=sys.stderr)
    return 2


def cmd_fix(args: argparse.Namespace) -> int:
    """Diagnose and auto-repair common project issues.

    Checks for manifest/lockfile drift, missing env activation scripts, and
    stale resolution cache, then offers to fix each one.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    auto = bool(getattr(args, "yes", False))
    fixes: list[str] = []

    # 1. Manifest / lockfile drift
    manifest = NoviumManifest.load(p_dir)
    lock = Lockfile.load(p_dir)
    drift = False
    if lock and lock.packages:
        from .smart import manifest_fingerprint
        try:
            raw = (p_dir / "novium.lock.json").read_text(encoding="utf-8")
            locked_fp = __import__("json").loads(raw).get("manifestFingerprint", "")
            if locked_fp and locked_fp != manifest_fingerprint(p_dir):
                drift = True
        except Exception:
            drift = True
    elif lock and not lock.packages:
        drift = True  # empty lockfile with a manifest is suspicious

    if drift:
        fixes.append("lockfile out of date with manifest")

    # 2. Missing env activation scripts
    mgr = EnvironmentManager(p_dir)
    env_json = mgr.env_dir / "env.json"
    missing_env = not env_json.is_file()
    if missing_env:
        fixes.append("missing environment activation scripts")

    # 3. Stale resolution cache
    res_cache = p_dir / ".novium" / "resolution-cache"
    stale_cache = res_cache.is_dir() and any(res_cache.iterdir())
    if stale_cache:
        fixes.append("stale resolution cache")

    # 4. Profile packages declared in manifest but missing from lockfile.
    if lock and lock.packages:
        locked_names = set(lock.packages.keys())
        for name in sorted(manifest.profile_dependencies):
            key = f"lang:{name}"
            alt_key = name
            if key not in locked_names and alt_key not in locked_names:
                prof = manifest.profile_dependencies[name]
                fixes.append(f"profile package '{name}' ({prof}) missing from lockfile")

    if not fixes:
        print("nupm fix: no issues found - project looks healthy.")
        return 0

    print(f"nupm fix: found {len(fixes)} issue(s) in {p_dir}:")
    for f in fixes:
        print(f"  - {f}")

    if bool(getattr(args, "dry_run", False)):
        print("[dry-run] no fixes applied.")
        return 0

    if not auto:
        if not sys.stdin.isatty():
            print("nupm fix: non-interactive; pass --yes to apply fixes.",
                  file=sys.stderr)
            return 1
        from . import ux

        if not ux.confirm("Apply all fixes"):
            print("nupm fix: aborted.")
            return 1

    applied = 0
    if "lockfile out of date with manifest" in fixes:
        fix_flags = _install_flags(args)
        fix_flags.pop("from_file", None)
        rc = execute_install(p_dir, registry_url=args.registry or "",
                             **fix_flags)
        if rc == 0:
            applied += 1
            print("  [fix] lockfile refreshed via `nupm install`.")
        else:
            print(f"  [fix] lockfile refresh failed (rc={rc}).", file=sys.stderr)

    if "missing environment activation scripts" in fixes:
        try:
            _materialize_environment(p_dir, json_out=False)
            applied += 1
            print("  [fix] environment activation scripts created.")
        except Exception as exc:
            print(f"  [fix] environment creation failed: {exc}", file=sys.stderr)

    if "stale resolution cache" in fixes:
        try:
            shutil.rmtree(res_cache, ignore_errors=True)
            applied += 1
            print("  [fix] stale resolution cache cleared.")
        except Exception as exc:
            print(f"  [fix] cache clear failed: {exc}", file=sys.stderr)

    print(f"nupm fix: applied {applied}/{len(fixes)} fix(es).")
    return 0 if applied == len(fixes) else 1


def cmd_rollback(args: argparse.Namespace) -> int:
    """Revert to the previous install snapshot.

    Restores novium.lock.json (and novium.json if a snapshot exists) from
    ``.novium/lockfile.prev.json`` written by the install engine on every
    successful install, then re-installs to match.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    auto = bool(getattr(args, "yes", False))
    snapshot = p_dir / ".novium" / "lockfile.prev.json"
    manifest_snapshot = p_dir / ".novium" / "manifest.prev.json"

    if not snapshot.is_file():
        print(f"nupm rollback: no previous snapshot found at {snapshot}",
              file=sys.stderr)
        print("Run `nupm install` once to create a snapshot.", file=sys.stderr)
        return 1

    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would restore {snapshot.name} (and manifest snapshot "
              f"if present) in {p_dir}")
        return 0

    if not auto:
        if not sys.stdin.isatty():
            print("nupm rollback: non-interactive; pass --yes to apply.",
                  file=sys.stderr)
            return 1
        print(f"nupm rollback: restore lockfile from {snapshot.name}?")
        from . import ux

        if not ux.confirm("Continue"):
            print("nupm rollback: aborted.")
            return 1

    # Restore lockfile
    shutil.copy2(snapshot, p_dir / "novium.lock.json")
    print("  [rollback] restored novium.lock.json from snapshot.")

    # Restore manifest if a snapshot exists
    if manifest_snapshot.is_file():
        shutil.copy2(manifest_snapshot, p_dir / "novium.json")
        print("  [rollback] restored novium.json from snapshot.")

    # Re-install to match the restored state
    flags = _install_flags(args)
    flags.pop("from_file", None)
    rc = execute_install(p_dir, registry_url=args.registry or "",
                         **flags)
    if rc == 0:
        print("nupm rollback: reinstalled to match restored snapshot.")
        return 0
    print(f"nupm rollback: reinstall failed (rc={rc}).", file=sys.stderr)
    return rc


def _pin_requirement(name: str, requirement: str, registry_url: str,
                     project_dir: Path) -> str:
    """Resolve a loose profile requirement to an exact version for --pin."""
    if requirement and requirement != "*" and not requirement.startswith(("^", "~")):
        return requirement  # already exact (or an unsupported complex spec)
    try:
        lock = Lockfile.load(project_dir)
        if lock:
            for entry in lock.packages.values():
                if entry.name == name:
                    return str(entry.version)
    except Exception:
        pass
    try:
        from .manifest import SemVer
        from .registry import PackageRegistry

        versions = PackageRegistry(registry_url).get_package_versions(name)
        exact: list[SemVer] = []
        for value in versions:
            try:
                exact.append(SemVer.parse(str(value)))
            except Exception:
                continue
        if exact:
            return str(max(exact))
    except Exception:
        pass
    return requirement


def _delegate_backend(args: argparse.Namespace, action: str,
                      packages: list[str]) -> int:
    """Run an external package manager through the NUPM facade."""
    import json as _json
    from dataclasses import asdict

    from . import backends, ux

    backend = getattr(args, "via", "")
    try:
        result = backends.run_backend(
            backend, action, packages, project_dir=Path.cwd(),
            dry_run=bool(getattr(args, "dry_run", False)),
            yes=bool(getattr(args, "yes", False) or ux.flag("yes")),
        )
    except backends.BackendError as exc:
        print(f"nupm --via {backend}: {exc}", file=sys.stderr)
        return 2
    if getattr(args, "json", False) or ux.flag("json"):
        print(_json.dumps(asdict(result), indent=2, sort_keys=True))
    else:
        print(backends.format_result(result))
    backends.record_backend_usage(backend, action, packages, Path.cwd())
    return 0 if result.ok else 1


def _estimate_install(project_dir: Path, registry_url: str, json_out: bool) -> int:
    """Preview the resolution plan, sizes and a rough download time."""
    from . import ux
    from .install import _load_registry_index
    from .manifest import NoviumManifest
    from .registry import PackageRegistry
    from .resolver import DependencyResolver

    manifest = NoviumManifest.load(project_dir)
    specs = manifest.all_dependencies()
    if not specs:
        print("No dependencies declared in manifest.")
        return 0
    index = _load_registry_index(PackageRegistry(registry_url))
    try:
        plan = DependencyResolver().resolve(specs, available_packages=index)
    except Exception as exc:
        print(f"nupm install --estimate: cannot resolve: {exc}", file=sys.stderr)
        return 1

    cache = PackageCache()
    rows: list[dict[str, Any]] = []
    total = 0
    for node in plan.nodes:
        entry: dict[str, Any] = {}
        for bucket in (node.name, f"{node.kind}:{node.name}"):
            versions = index.get(bucket) or {}
            if isinstance(versions, dict):
                entry = entry or (versions.get(str(node.version)) or {})
        size = 0
        for key in ("size", "downloadSize", "bytes", "archiveSize"):
            if str(entry.get(key, "")).isdigit():
                size = int(entry[key])
                break
        source = str(entry.get("source", "") or node.source)
        if not size and source:
            try:
                import urllib.parse
                import urllib.request

                parsed = urllib.parse.urlparse(source)
                if parsed.scheme == "file":
                    size = Path(urllib.request.url2pathname(parsed.path)).stat().st_size
                elif parsed.scheme in ("http", "https"):
                    request = urllib.request.Request(source, method="HEAD")
                    with urllib.request.urlopen(request, timeout=5) as response:
                        declared = response.headers.get("Content-Length")
                        if declared and declared.isdigit():
                            size = int(declared)
            except Exception:
                pass  # best-effort estimate; unknown size is acceptable
        cached = cache.has(node.name, node.version, node.kind)
        if cached and not size:
            pkg = cache.get(node.name, node.version, node.kind)
            if pkg and pkg.path.is_dir():
                size = _dir_size(pkg.path)
        total += size
        rows.append({"name": node.name, "version": str(node.version),
                     "kind": node.kind, "bytes": size, "cached": cached})

    raw_rate = os.environ.get("NOVIUM_ESTIMATE_RATE_MBPS", "20")
    try:
        rate = max(0.1, float(raw_rate)) * 1024 * 1024
    except ValueError:
        rate = 20 * 1024 * 1024
    estimate = ux.duration(total / rate) if total else "unknown (no size metadata)"
    payload = {"packages": rows, "total_bytes": total, "cached": sum(r["cached"] for r in rows),
               "estimate": estimate, "rate_mbps": rate / (1024 * 1024)}
    if json_out:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    print(f"Install estimate for {project_dir} ({len(rows)} package(s)):")
    for row in rows:
        flag = "cached" if row["cached"] else (ux.human_bytes(row["bytes"]) if row["bytes"] else "size unknown")
        print(f"  [{row['kind']}] {row['name']}@{row['version']}: {flag}")
    print(f"  total: {ux.human_bytes(total)}  ~{estimate} at "
          f"{rate / (1024 * 1024):.0f} MB/s (rough; actual speed varies)")
    ux.hint("nupm i   (perform the install)")
    return 0


def _py_launcher_version(version: str) -> str:
    """Check whether Windows' `py` launcher already provides ``version``.

    An exact patch match is preferred; otherwise a matching major.minor from
    the launcher is accepted (e.g. requesting 3.12.15 with 3.12.10 installed).
    """
    if sys.platform != "win32" or not version:
        return ""
    parts = version.split(".")
    if len(parts) < 2:
        return ""
    wanted = (int(parts[0]), int(parts[1]))
    flags = [f"-3.{parts[1]}", "-3"]
    for flag in flags:
        try:
            proc = subprocess.run(
                ["py", flag, "-c",
                 "import sys;print('.'.join(map(str,sys.version_info[:3])))"],
                capture_output=True, text=True, timeout=15, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        text = proc.stdout.strip()
        if proc.returncode != 0 or not text:
            continue
        found = tuple(int(part) for part in text.split(".")[:2] if part.isdigit())
        if found == wanted:
            return text
    return ""


def _install_external_tool(args: argparse.Namespace, name: str,
                           version: str) -> int | None:
    """Install a known external tool via onboarding. Returns None if unknown."""
    from . import onboard, theme, ux

    req = onboard.requirements().get(name.strip().lower())
    if req is None:
        return None
    scope = "global" if getattr(args, "install_global", False) else "user"
    found = onboard.detect(req)
    label = req.label + (f" {version}" if version else "")
    if found.get("ok") and not version:
        print(theme.status("ok", label, f"{found.get('version')} already installed"))
        return 0
    if req.key == "python" and version:
        from_py = _py_launcher_version(version)
        if from_py:
            print(theme.status("ok", label,
                               f"available via py launcher ({from_py})"))
            return 0
    action = onboard.Action(
        key=req.key, label=label, kind="install",
        current=found.get("version") or ("missing" if not found.get("installed") else "unknown"),
        wanted=version or "present", reason=req.why,
        steps=onboard.steps_for_version(req, onboard.platform_key(), scope, version),
        required=req.required,
    )
    yes = bool(getattr(args, "global_yes", False) or ux.flag("yes"))

    def approve(prompt: str) -> bool:
        if not sys.stdin.isatty():
            print(f"nupm: non-interactive; declining ({prompt})", file=sys.stderr)
            print("Try: re-run with --yes to apply", file=sys.stderr)
            return False
        return ux.confirm(prompt)

    print(theme.header(f"nupm i - {label}"))
    for step in action.steps:
        if step.command:
            print(theme.status("info", "install", " ".join(step.command)))
        elif step.note:
            print(theme.status("info", "install", step.note))
    result = onboard.apply_plan([action], yes=yes, scope=scope, confirm=approve)
    if result["applied"]:
        print(theme.status("ok", f"installed {label}"))
        return 0
    if result["skipped"]:
        print(theme.status("warn", "install skipped", "run the printed command manually"))
    return 1


def _install_via_winget_cli(spec: str, version: str) -> int | None:
    """Install a package via the winget CLI as a fallback for packages
    not present in the Novium registry.

    Returns the winget exit code, or None if winget is not available
    or the platform is not Windows.
    """
    if not sys.platform.startswith("win"):
        return None
    import shutil as _shutil
    if not _shutil.which("winget"):
        return None

    pkg_id = spec
    if "@" in pkg_id and not version:
        pkg_id = pkg_id.split("@", 1)[0]
    if version:
        version_arg = ["--version", version]
    else:
        version_arg = []

    import subprocess as _subprocess
    try:
        result = _subprocess.run(
            ["winget", "install", "--id", pkg_id, "--silent",
             "--accept-source-agreements", *version_arg],
            capture_output=True, text=True, timeout=600,
        )
        if result.returncode in (0, 3010):
            print(f"nupm i: installed {pkg_id} via winget")
            return 0
        print(f"nupm i: winget install failed for {pkg_id}: "
              f"{(result.stderr or result.stdout or '').strip()[:200]}",
              file=sys.stderr)
        return result.returncode
    except (_subprocess.SubprocessError, OSError) as exc:
        print(f"nupm i: winget CLI error for {pkg_id}: {exc}", file=sys.stderr)
        return 1


def cmd_install(args: argparse.Namespace) -> int:
    """Install and resolve all dependencies.

    Supports --dev / --usual profiles (added to the manifest so they persist),
    --no-dev / --no-usual to remove profile packages, --pin to pin exact
    versions, and --platform to filter profile packages by host platform.
    """
    import json as _json
    if getattr(args, "insecure", False):
        os.environ["NOVIUM_INSECURE_DOWNLOAD"] = "1"
    json_out = bool(getattr(args, "json", False))
    if getattr(args, "estimate", False):
        return _estimate_install(Path.cwd(), getattr(args, "registry", "") or "",
                                 bool(getattr(args, "json", False)))
    if getattr(args, "via", ""):
        spec = (getattr(args, "package", "") or "").strip()
        if getattr(args, "via", "") == "winget":
            # Explicit winget-CLI install (`nupm i --via winget Git.Git`).
            if not spec:
                print("nupm install: --via winget needs a package id "
                      "(e.g. Git.Git)", file=sys.stderr)
                return 2
            if not sys.platform.startswith("win"):
                from . import ux
                from .errors import format_error

                ux.error("winget installs require Windows", code="5-06")
                print(format_error("5-06", f"--via winget {spec}"),
                      file=sys.stderr)
                return 1
            rc = _install_via_winget_cli(
                spec, getattr(args, "version", "")
                or getattr(args, "flag_version", ""))
            if rc is None:
                from .errors import format_error

                print(format_error("2-11", "winget CLI not found on PATH"),
                      file=sys.stderr)
                return 1
            return rc
        packages = [spec] if spec else [
            d.name for d in NoviumManifest.load(Path.cwd()).all_dependencies()]
        return _delegate_backend(args, "install", packages)
    flags = _install_flags(args)
    from_file = flags.pop("from_file", "")
    background = bool(getattr(args, "background", False))

    page_url = (getattr(args, "from_page", "") or "").strip()
    if page_url:
        from . import engine, theme

        try:
            options = engine.discover_downloads(page_url)
        except Exception as exc:
            print(f"nupm i: could not read {page_url}: {exc}", file=sys.stderr)
            return 1
        if not options:
            print(f"nupm i: no downloadable files found at {page_url}", file=sys.stderr)
            return 1
        print(theme.header(f"Downloads at {page_url}"))
        for index, option in enumerate(options[:20], 1):
            detail = f"{option.version or 'version?'}  {option.archive}  {option.url}"
            print(theme.status("info", f"{index:>2}. {option.label}", detail))
        if getattr(args, "list", False):
            return 0
        pick = int(getattr(args, "pick", 0) or 0)
        if not pick:
            if sys.stdin.isatty():
                try:
                    answer = input(theme.ask(
                        f"Install which option (1-{len(options)}, Enter for 1): "))
                except (EOFError, KeyboardInterrupt):
                    return 1
                pick = int(answer) if answer.strip().isdigit() else 1
            else:
                pick = 1
        if not 1 <= pick <= len(options):
            print(f"nupm i: pick must be 1..{len(options)}", file=sys.stderr)
            return 1
        selected = options[pick - 1]
        name = (getattr(args, "name", "") or "").strip() or \
            engine.infer_tool_name(selected.label, selected.url)
        chosen_version = ((getattr(args, "flag_version", "") or "")
                          or (getattr(args, "version", "") or "")
                          or selected.version)
        try:
            result = engine.install_custom(
                name, selected.url, version=chosen_version,
                archive=getattr(args, "archive", "") or selected.archive,
                executables=tuple(getattr(args, "exe", "") or ()),
                sha256=getattr(args, "sha256", "") or "",
                scope="global" if getattr(args, "install_global", False) else "user",
            )
        except Exception as exc:
            print(f"nupm i: install failed: {exc}", file=sys.stderr)
            return 1
        print(theme.status("ok", f"installed {name} {result['version']}", result["root"]))
        return 0

    from_url = (getattr(args, "from_url", "") or "").strip()
    if from_url:
        from . import engine, theme

        name = (getattr(args, "name", "") or "").strip()
        custom_version = ((getattr(args, "flag_version", "") or "")
                          or (getattr(args, "version", "") or "")).strip()
        try:
            result = engine.install_custom(
                name or "tool", from_url, version=custom_version,
                archive=getattr(args, "archive", "") or "",
                executables=tuple(getattr(args, "exe", "") or ()),
                sha256=getattr(args, "sha256", "") or "",
                scope="global" if getattr(args, "install_global", False) else "user",
            )
        except Exception as exc:
            from .guard import redact

            print(redact(str(exc)), file=sys.stderr)
            return 1
        print(theme.status("ok", f"installed {name or 'tool'} {result['version']}",
                           result["root"]))
        for exe in result["exes"]:
            print(theme.status("info", "executable", exe))
        return 0

    # `nupm i <spec>`: a family member (compiler/runtime/emulator/lang/upm)
    # installs as a versioned toolchain; any other spec is added to the
    # manifest and installed in one step.
    spec = (getattr(args, "package", "") or "").strip()
    version = ((getattr(args, "flag_version", "") or "")
               or (getattr(args, "version", "") or "")).strip()
    if "@" in spec and not version:
        name, candidate = spec.split("@", 1)
        # Only exact numeric versions are tool pins. Ranges like `^8` / `~1.2`
        # stay registry specs and fall through to cmd_add.
        if re.fullmatch(r"\d+(?:\.\d+){0,2}(?:[-_.]?(?:rc|a|b)\d+)?",
                        candidate.strip()):
            spec, version = name, candidate
    if spec in _NOVIUM_ECOSYSTEM_SPECS:
        return _install_novium_ecosystem_spec(spec, args, json_out)
    if spec and not from_file:
        installed = _install_external_tool(args, spec, version)
        if installed is not None:
            return installed
        if version:
            spec = f"{spec}@{version}"
        from .family import toolchain_install_spec
        toolchain = toolchain_install_spec(spec)
        if toolchain is not None:
            name, version, source, kind = toolchain
            print(f"nupm i: installing {kind} toolchain {name}@{version} "
                  f"from {source}")
            return cmd_runtime(argparse.Namespace(
                action="install", name=name, version=version,
                source=source, kind=kind, active=True))
        rc = cmd_add(args)
        if rc != 0 and sys.platform.startswith("win"):
            # Fall back to the winget CLI for packages not in the registry.
            # Winget ids are always Publisher.Package, so only dotted specs
            # are worth trying: shelling out for plain names ("curl@^8",
            # "not-a-tool") would just surface a confusing winget error.
            if "." in (spec or "").split("@", 1)[0]:
                winget_rc = _install_via_winget_cli(spec, version)
                if winget_rc is not None:
                    return winget_rc
        return rc

    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)

    # --- Profile management -------------------------------------------------
    dev = bool(getattr(args, "dev", False))
    usual = bool(getattr(args, "usual", False))
    no_dev = bool(getattr(args, "no_dev", False))
    no_usual = bool(getattr(args, "no_usual", False))
    pin = bool(getattr(args, "pin", False))
    platform = getattr(args, "platform", "") or None

    if dev and usual:
        print("nupm install: --dev and --usual are mutually exclusive; pick one.",
              file=sys.stderr)
        return 1
    if no_dev and no_usual:
        print("nupm install: --no-dev and --no-usual are mutually exclusive; pick one.",
              file=sys.stderr)
        return 1

    # Remove profile packages from manifest when --no-dev / --no-usual is used.
    removed = 0
    if no_dev or no_usual:
        target = "dev" if no_dev else "usual"
        for name, prof in list(m.profile_dependencies.items()):
            if prof == target:
                m.dependencies.pop(name, None)
                m.python_dependencies.pop(name, None)
                m.crate_dependencies.pop(name, None)
                m.profile_dependencies.pop(name, None)
                removed += 1
        if removed:
            m.save(p_dir)
            print(f"nupm install: removed {removed} package(s) from '{target}' "
                  f"profile in manifest.")

    # Add profile packages from --dev / --usual flags.
    added = 0
    profile = "dev" if dev else ("usual" if usual else None)
    if profile:
        pkgs = get_profile(profile)
        if not pkgs:
            print(f"nupm install: unknown profile '{profile}'.",
                  file=sys.stderr)
            print(f"Available profiles: {', '.join(profile_names())}",
                  file=sys.stderr)
            return 1
        pkgs = filter_for_platform(pkgs, platform)
        skipped = len(get_profile(profile)) - len(pkgs)
        for pkg in pkgs:
            req = pkg.requirement
            if pin:
                req = _pin_requirement(pkg.name, req, args.registry or "", p_dir)
            _apply_dependency(m, pkg.name, req, pkg.kind, source=pkg.source)
            m.profile_dependencies[pkg.name] = profile
            added += 1
        if added:
            m.save(p_dir)
            msg = f"nupm install: added {added} package(s) from '{profile}' "
            msg += "profile to manifest (they will persist across reinstalls)."
            if skipped:
                msg += f" ({skipped} skipped on this platform)."
            print(msg)

    # Auto-install profiles declared in the manifest (persistence on every install).
    auto_added = 0
    for prof_name, pkg_names in sorted((m.profiles or {}).items()):
        if prof_name in ("dev", "usual"):
            # Built-in profiles are handled via --dev/--usual flags, not auto.
            continue
        for pkg_name in pkg_names:
            if pkg_name in m.profile_dependencies:
                continue  # already tracked
            # Find the package spec from the profile definition.
            pkgs = get_profile(prof_name)
            profile_pkg = next((p for p in pkgs if p.name == pkg_name), None)
            if profile_pkg is None:
                continue
            req = profile_pkg.requirement
            if pin:
                req = _pin_requirement(pkg_name, req, args.registry or "", p_dir)
            _apply_dependency(m, pkg_name, req, profile_pkg.kind,
                             source=profile_pkg.source)
            m.profile_dependencies[pkg_name] = prof_name
            auto_added += 1
    if auto_added:
        m.save(p_dir)
        print(f"nupm install: auto-installed {auto_added} package(s) from "
              f"manifest-declared profile(s).")

    if background:
        from .jobs import create_job
        job_id = create_job("install", {
            "project_dir": str(Path.cwd()),
            "registry_url": args.registry or "",
            "package_spec": None,
            "allow_source": flags["allow_source"],
            "jobs": flags["jobs"],
            "require_signature": flags["require_signature"],
            "publisher_key": flags["publisher_key"],
            "dry_run": flags["dry_run"],
            "json_out": flags["json_out"],
            "frozen": flags["frozen"],
            "offline": flags["offline"],
            "editable": False,
            "auto_install": flags["auto_install"],
            "interactive": flags["interactive"],
            "missing_only": flags["missing_only"],
            "install_to": flags["install_to"],
            "reinstall": flags["reinstall"],
        })
        print(f"Background job queued: {job_id}")
        print(f"  Run `nupm job status {job_id}` to check progress.")
        return 0
    if from_file:
        # Install multiple specs from a file, one per line.
        specs: list[str] = []
        try:
            with open(from_file, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        specs.append(line)
        except OSError as exc:
            print(f"nupm install: cannot read {from_file}: {exc}", file=sys.stderr)
            return 1
        if not specs:
            print(f"nupm install: no package specs found in {from_file}.",
                  file=sys.stderr)
            return 1
        rc = 0
        for spec in specs:
            print(f"nupm install: {spec}")
            spec_rc = execute_install(Path.cwd(), registry_url=args.registry or "",
                                      package_spec=spec, **flags)
            if spec_rc != 0:
                rc = spec_rc
        if json_out and not flags["dry_run"]:
            print(_json.dumps({"ok": rc == 0, "action": "install", "from_file": from_file}))
        return rc
    json_out = bool(getattr(args, "json", False))
    rc = execute_install(Path.cwd(), registry_url=args.registry or "",
                         **flags)
    if json_out and not flags["dry_run"]:
        print(_json.dumps({"ok": rc == 0, "action": "install"}))
    return rc


# ---------------------------------------------------------------------------
# Novium ecosystem shortcut installs: agent-skill, dataset-compiler, agent-improve
# ---------------------------------------------------------------------------

def _novium_workspace_root() -> Path:
    """Resolve the Novium stack workspace root from this file's location.

    File: <root>/Novium Universal Package Manager/nupm/commands.py
    -> parents[2] = <root> (the "Novium software stack" workspace root).
    """
    return Path(__file__).resolve().parents[2]


def _novium_ecosystem_project(spec: str) -> Path | None:
    """Return the local project directory for an ecosystem spec, or None."""
    _kind, project_name = _NOVIUM_ECOSYSTEM_SPECS[spec]
    project_path = _novium_workspace_root() / project_name
    return project_path if project_path.is_dir() else None


def _read_project_version(project_path: Path) -> str:
    """Read ``version`` from a project's novium.json."""
    meta = project_path / "novium.json"
    if not meta.is_file():
        return "0.0.0"
    try:
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
        return str(data.get("version", "0.0.0"))
    except Exception:
        return "0.0.0"


def _install_novium_ecosystem_spec(
    spec: str, args: argparse.Namespace, json_out: bool,
) -> int:
    """Install a Novium ecosystem package (agent-skill / dataset-compiler)
    directly from its local workspace project, then optionally install both
    when ``spec == "agent-improve"``.
    """
    if spec == "agent-improve":
        rc1 = _install_novium_ecosystem_spec("agent-skill", args, json_out)
        rc2 = _install_novium_ecosystem_spec("dataset-compiler", args, json_out)
        if not json_out:
            print(f"nupm install agent-improve: agent-skill rc={rc1}, "
                  f"dataset-compiler rc={rc2}")
        return 0 if (rc1 == 0 and rc2 == 0) else 1

    if spec not in _NOVIUM_ECOSYSTEM_SPECS:
        if not json_out:
            print(f"nupm install: unknown ecosystem spec '{spec}'.",
                  file=sys.stderr)
        return 2

    kind, _project_name = _NOVIUM_ECOSYSTEM_SPECS[spec]
    project_path = _novium_ecosystem_project(spec)
    if project_path is None:
        if not json_out:
            print(f"nupm install: {spec} project not found in workspace "
                  f"({_novium_workspace_root()}).", file=sys.stderr)
        return 1

    version = _read_project_version(project_path)
    p_dir = Path.cwd()

    # --- Record dependency in the current project's novium.json -----------
    m = NoviumManifest.load(p_dir)
    source_str = str(project_path)
    if kind == "skill":
        m.skill_dependencies = [d for d in m.skill_dependencies
                                if d.get("name") != spec]
        m.skill_dependencies.append({
            "name": spec, "version": f"^{version}", "source": source_str})
    elif kind == "dataset":  # pragma: no branch - only skill/dataset reach here
        m.dataset_dependencies = [d for d in m.dataset_dependencies
                                  if d.get("name") != spec]
        m.dataset_dependencies.append({
            "name": spec, "version": f"^{version}", "source": source_str})
    m.save(p_dir)

    # --- Install via the domain handler -----------------------------------
    node = ResolvedNode(
        name=spec, version=SemVer.parse(version), kind=kind,
        source=source_str, checksum="",
        dependencies={}, options={"source": source_str})

    cache = PackageCache()
    proj_lock = p_dir / ".novium" / ".nupm-project.lock"
    from .locking import FileLock as _FileLock
    with _FileLock(proj_lock):
        handler = get_handler(kind)
        handler.install(node, p_dir, cache)

    # --- Record in lockfile (merge with existing, never overwrite) --------
    lock = Lockfile.load(p_dir) or Lockfile()
    lock.packages[f"{kind}:{spec}"] = LockEntry(
        name=spec, version=SemVer.parse(version), kind=kind,
        source=source_str, checksum="",
        dependencies={}, options={"source": source_str})
    lock.save(p_dir)

    # --- Post-install wiring (mcp_registry.json / datasets.json) ----------
    try:
        handler.post_install(p_dir, [node])
    except Exception as exc:  # pragma: no cover - best effort
        if not json_out:
            print(f"warning: post_install for {spec} degraded: {exc}",
                  file=sys.stderr)

    # --- Materialize environment ------------------------------------------
    with contextlib.suppress(Exception):  # pragma: no cover - best effort
        _materialize_environment(p_dir, json_out=json_out)

    if not json_out:
        print(f"[ok] Installed [{kind}] {spec} "
              f"@{version} from {project_path}")
        print(f"    -> {kind}s registered in {p_dir / '.novium'}")
    return 0


# ---------------------------------------------------------------------------
# Novium ecosystem shortcut one-off exec: agent-skill, dataset-compiler,
# agent-improve  (run without installing to the project)
# ---------------------------------------------------------------------------

_ECOSYSTEM_ENTRY_CANDIDATES: tuple[str, ...] = (
    "cli.py", "main.py", "app.py", "run", "start",
    "bin/install.mjs", "bin/cli.py", "bin/main.py",
)


def _find_ecosystem_entrypoint(project_path: Path) -> Path | None:
    """Find a runnable entrypoint inside an ecosystem project directory."""
    for cand in _ECOSYSTEM_ENTRY_CANDIDATES:
        p = project_path / cand
        if p.is_file():
            return p
    # Fall back: any .py/.mjs/.js at root or in bin/
    for sub in (".", "bin"):
        d = project_path / sub
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in (".py", ".mjs", ".js"):
                return f
    return None


def _x_novium_ecosystem_spec(
    spec: str, args: argparse.Namespace, extra: list[str],
) -> int:
    """Run a Novium ecosystem package one-off (no project install).

    Resolves the local workspace project, finds its entrypoint, and executes
    it with ``extra`` forwarded. Returns the subprocess return code.
    """
    _kind, _project_name = _NOVIUM_ECOSYSTEM_SPECS[spec]
    project_path = _novium_ecosystem_project(spec)
    if project_path is None:
        print(f"nupm x: {spec} project not found in workspace "
              f"({_novium_workspace_root()}).", file=sys.stderr)
        return 1

    entrypoint = _find_ecosystem_entrypoint(project_path)
    if entrypoint is None:
        print(f"nupm x: no executable entrypoint found in {project_path}",
              file=sys.stderr)
        return 1

    import subprocess as _subprocess

    suffix = entrypoint.suffix.lower()
    if suffix == ".py":
        cmd = ["python", str(entrypoint), *extra]
    elif suffix in (".mjs", ".js"):
        cmd = ["node", str(entrypoint), *extra]
    else:
        cmd = [str(entrypoint), *extra]

    env = os.environ.copy()
    print(f"nupm x: running {spec} -> {' '.join(cmd)}")
    try:
        result = _subprocess.run(cmd, env=env, cwd=str(project_path))
    except FileNotFoundError as exc:
        print(f"nupm x: could not run {entrypoint}: {exc}", file=sys.stderr)
        return 1
    return result.returncode


def _ver_sort_key(v: str) -> tuple[int, SemVer]:
    sv = SemVer.try_parse(v)
    return (1, sv) if sv is not None else (0, SemVer.parse("0.0.0"))


#: Category filters for `nupm search --browser/--lang/...`: each flag keeps
#: packages whose name/description/tags contain ANY keyword (OR within a
#: filter); enabling several flags ANDs the groups.
SEARCH_FILTERS: dict[str, tuple[str, ...]] = {
    "browser": ("chrome", "firefox", "safari", "edge", "opera", "vivaldi",
                "brave", "tor browser", "waterfox", "maxthon", "yandex",
                "basilisk", "browser"),
    "lang": ("python", "nodejs", "node ", "openjdk", "jdk ", "java ",
             "golang", "go-lang", "go ", "rustup", "rust", "strawberryperl",
             "perl", "php", "ruby", "lua", "dotnet", "sdkman", "compiler"),
    "editor": ("visualstudiocode", "vs code", "vscode", "notepad++",
               "neovim", "sublime", "vim ", "emacs", "intellij",
               "jetbrains", "studio code", "editor"),
    "media": ("vlc", "spotify", "blender", "obs ", "audacity", "gimp",
              "inkscape", "handbrake", "ffmpeg", "mpv", "itunes", "kdenlive",
              "media player", "video", "music"),
    "dev": ("docker", "postman", "insomnia", "wireshark", "putty", "winscp",
            "terraform", "kubernetes", "kubectl", "httpie", "git ", "git.",
            "github", "gitlab", "api client"),
    "runtime": ("runtime", "jdk", "jre", "dotnet", "nodejs", "python",
                "rustup", "golang", "openjdk", "interpreter"),
    "terminal": ("terminal", "alacritty", "wezterm", "powershell", "kitty",
                 "hyper", "conemu", "ssh "),
}


def _matches_filters(entry: dict[str, Any],
                     enabled: list[str]) -> bool:
    blob = " ".join([entry["name"], entry["description"],
                     " ".join(entry["tags"] or [])]).lower()
    return all(any(kw in blob for kw in SEARCH_FILTERS[f]) for f in enabled)


def cmd_search(args: argparse.Namespace) -> int:
    """Search registry indexes (name/description/tags) for matching packages."""
    if getattr(args, "via", ""):
        query = (getattr(args, "query", "") or "").strip()
        return _delegate_backend(args, "search", [query] if query else [])
    query = (getattr(args, "query", "") or "").strip().lower()
    kind_filter = (getattr(args, "kind", "") or "").lower()
    registry = PackageRegistry(getattr(args, "registry", "") or "")
    try:
        index = _load_registry_index(registry)
    except RegistrySignatureError as exc:
        print(f"nupm: {exc}", file=sys.stderr)
        return 1

    known_kinds = {"lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware"}
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for bucket, versions in index.items():
        if not isinstance(versions, dict):
            continue
        if ":" in bucket and bucket.split(":", 1)[0] in known_kinds:
            continue  # skip kind-prefixed duplicate buckets
        for ver, meta in versions.items():
            if not isinstance(meta, dict):
                continue
            name = meta.get("name", bucket)
            kind = (meta.get("kind") or "lang").lower()
            entry = merged.setdefault(
                (name, kind),
                {"name": name, "kind": kind, "versions": set(),
                 "description": "", "tags": []})
            entry["versions"].add(str(ver))
            if meta.get("description"):
                entry["description"] = meta["description"]
            if meta.get("tags"):
                entry["tags"] = meta["tags"]

    results = []
    enabled_filters = [f for f in SEARCH_FILTERS
                       if getattr(args, f.replace("-", "_"), False)]
    for entry in merged.values():
        if kind_filter and entry["kind"] != kind_filter:
            continue
        blob = " ".join([entry["name"], entry["description"],
                         " ".join(entry["tags"] or [])]).lower()
        if query and query not in blob:
            continue
        if not _matches_filters(entry, enabled_filters):
            continue
        versions = sorted(entry["versions"], key=_ver_sort_key, reverse=True)
        results.append({
            "name": entry["name"],
            "kind": entry["kind"],
            "latest": versions[0] if versions else "",
            "versions": versions,
            "description": entry["description"],
        })
    results.sort(key=lambda r: (r["name"], r["kind"]))

    if getattr(args, "json", False):
        print(json.dumps({"query": query, "results": results}, indent=2, sort_keys=True))
        return 0

    if not results:
        target = repr(query) if query else "the empty query"
        print(f"No packages matched {target}.")
        return 0
    for r in results:
        latest = f"latest {r['latest']}" if r["latest"] else "no versions"
        verlist = ", ".join(r["versions"][:8]) + (" …" if len(r["versions"]) > 8 else "")
        print(f"  {r['name']} [{r['kind']}]  {latest}   ({verlist})")
        if r["description"]:
            print(f"      {r['description']}")
    print(f"\n{len(results)} package(s) found.")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if getattr(args, "via", ""):
        return _delegate_backend(args, "list", [])
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        if bool(getattr(args, "json", False)):
            print(json.dumps({"count": 0, "packages": []}, indent=2, sort_keys=True))
        else:
            print("No packages locked. Run `nupm install` first.")
        return 0

    m = NoviumManifest.load(p_dir)
    profile_filter = getattr(args, "profile", "") or ""
    json_out = bool(getattr(args, "json", False))

    rows: list[dict[str, Any]] = []
    for name, entry in sorted(lock.packages.items()):
        if args.kind and entry.kind != args.kind:
            continue
        # Profile dependencies are keyed by plain package name, while `name`
        # here is a kind-aware lockfile key such as "lang:curl".
        dep_profile = m.profile_dependencies.get(entry.name, "")
        if profile_filter and dep_profile != profile_filter:
            continue
        tag = f" [{dep_profile}]" if dep_profile else ""
        row = {
            "kind": entry.kind,
            "name": entry.name,
            "version": str(entry.version),
            "source": entry.source or "local",
            "profile": dep_profile,
        }
        rows.append(row)
        if json_out:
            continue
        print(f"  - [{entry.kind}] {name} v{entry.version}{tag} (source: {entry.source or 'local'})")

    if json_out:
        print(json.dumps({
            "project": p_dir.name,
            "lockfile_version": lock.version,
            "count": len(rows),
            "packages": rows,
        }, indent=2, sort_keys=True))
    else:
        print(f"Locked packages in {p_dir.name} (lockfile v{lock.version}): {len(rows)} package(s).")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    p_dir = Path(args.path or ".").resolve()
    out_dir = Path(args.out).resolve() if args.out else None
    if bool(getattr(args, "dry_run", False)):
        target = out_dir if out_dir is not None else p_dir / "dist"
        print(f"[dry-run] would pack {p_dir} into {target}")
        return 0
    archive, meta = PackageRegistry.pack(p_dir, out_dir)
    print(f"Successfully packaged: {archive}")
    print(f"Checksum (sha256): {meta['sha256']}")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    p_dir = Path(args.path or ".").resolve()
    reg_path = Path(args.registry).resolve() if args.registry else Path.home() / ".novium" / "local-registry"
    sign_key = ""
    key_arg = getattr(args, "key", "")
    publisher = getattr(args, "publisher", "") or ""
    if key_arg or publisher:
        from .signing import crypto_available
        if not crypto_available():
            print("nupm: signing requires 'cryptography'", file=sys.stderr)
            return 2
        if not key_arg:
            print("nupm: --publisher requires --key", file=sys.stderr)
            return 2
        sign_key = Path(key_arg).read_text(encoding="utf-8").strip()
    remote_url = getattr(args, "url", "") or ""
    if bool(getattr(args, "dry_run", False)):
        target = remote_url or str(reg_path)
        signed = " (signed)" if sign_key else ""
        print(f"[dry-run] would publish {p_dir} to {target}{signed}")
        return 0
    if remote_url:
        token = getattr(args, "token", "") or os.environ.get(
            "NOVIUM_REGISTRY_TOKEN", "")
        meta = PackageRegistry.publish_remote(
            p_dir, remote_url, token=token, sign_key=sign_key,
            publisher=publisher)
        signed = " (signed)" if sign_key else ""
        print(f"Published {meta['name']}@{meta['version']} to "
              f"{remote_url.rstrip('/')}/files/registry.json{signed}")
        return 0
    meta = PackageRegistry.publish_local(p_dir, reg_path, sign_key=sign_key, publisher=publisher)
    signed = " (signed)" if sign_key else ""
    print(f"Published {meta['name']}@{meta['version']} to {reg_path}{signed}")
    return 0


def cmd_vendor(args: argparse.Namespace) -> int:
    """Materialize the locked dependency tree into ./vendor for air-gapped
    or audited builds (cargo vendor / pip download style)."""
    p_dir = Path(args.path or ".").resolve()
    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        print("No packages locked. Run `nupm install` first.", file=sys.stderr)
        return 1

    cache = PackageCache()
    out = Path(args.out or p_dir / "vendor")
    dry_run = bool(getattr(args, "dry_run", False))
    json_out = bool(getattr(args, "json", False))

    if not dry_run:
        out.mkdir(parents=True, exist_ok=True)

    vendored: list[dict[str, Any]] = []
    for _key, entry in sorted(lock.packages.items()):
        kind = entry.kind
        name = entry.name
        ver = str(entry.version)
        label = f"{kind}:{name}@{ver}"
        dest = out / kind / name / ver

        cached = cache.get(name, ver, kind)
        src: Path | None = None
        if cached and cached.path.is_dir():
            src = cached.path
        else:
            # Fall back to the project store if the package was installed there.
            from .cache import local_store_dir
            proj_store = local_store_dir(p_dir, kind, name, ver)
            src = proj_store if proj_store.is_dir() else None

        if src is None:
            msg = f"{label}: not in cache or project store"
            if json_out:
                vendored.append({"label": label, "status": "missing", "reason": msg})
            else:
                print(f"  [skip] {msg}", file=sys.stderr)
            continue

        if dry_run:
            if json_out:
                vendored.append({"label": label, "status": "would-vendor",
                                 "source": str(src), "dest": str(dest)})
            else:
                print(f"  [would] {label} -> {dest}")
            continue

        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        # Symlink into vendor when possible (same volume), byte-copy otherwise.
        try:
            os.symlink(src, dest, target_is_directory=True)
            method = "symlink"
        except OSError:
            shutil.copytree(src, dest, symlinks=True)
            method = "copy"

        if json_out:
            vendored.append({"label": label, "status": "vendored",
                             "method": method, "source": str(src), "dest": str(dest)})
        else:
            print(f"  [ok] {label} -> {dest} ({method})")

    if json_out:
        print(json.dumps({"vendored": vendored, "count": len(vendored),
                          "out": str(out), "dryRun": dry_run},
                         indent=2, sort_keys=True))
    else:
        print(f"Vendored {len(vendored)} package(s) into {out}")
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    """Remove packages from the lockfile and store that are no longer
    required by novium.json (like `npm prune` / `cargo remove --unused`)."""
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    dry_run = bool(getattr(args, "dry_run", False))
    json_out = bool(getattr(args, "json", False))

    manifest = NoviumManifest.load(p_dir)
    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        if json_out:
            print(json.dumps({"pruned": [], "kept": 0, "dryRun": dry_run},
                             indent=2, sort_keys=True))
        print("No packages locked. Nothing to prune.")
        return 0

    required: set[str] = set()
    for spec in manifest.all_dependencies():
        required.add(spec.name)

    cache = PackageCache()
    pruned: list[dict[str, str]] = []
    kept = 0
    for key, entry in sorted(lock.packages.items()):
        name = entry.name
        if name in required:
            kept += 1
            continue
        label = f"{entry.kind}:{name}@{entry.version}"
        if dry_run:
            pruned.append({"key": key, "name": name, "kind": entry.kind,
                           "version": str(entry.version), "status": "would-prune"})
            if not json_out:
                print(f"  [would] prune {label}")
            continue
        # Remove from project store.
        from .cache import local_store_dir
        proj_store = local_store_dir(p_dir, entry.kind, name, str(entry.version))
        if proj_store.is_dir():
            shutil.rmtree(proj_store, ignore_errors=True)
        # Remove from global cache too.
        cache_dir = cache.package_path(name, str(entry.version), entry.kind)
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir, ignore_errors=True)
        # Remove from lockfile.
        del lock.packages[key]
        pruned.append({"key": key, "name": name, "kind": entry.kind,
                       "version": str(entry.version), "status": "pruned"})
        if not json_out:
            print(f"  [ok] pruned {label}")

    if dry_run:
        if json_out:
            print(json.dumps({"pruned": pruned, "kept": kept, "dryRun": True},
                             indent=2, sort_keys=True))
        else:
            print(f"Prune dry-run: {len(pruned)} package(s) would be removed, "
                  f"{kept} kept.")
        return 0

    lock.save(p_dir)
    with contextlib.suppress(Exception):
        _materialize_environment(p_dir, json_out=json_out)

    if json_out:
        print(json.dumps({"pruned": pruned, "kept": kept, "dryRun": False},
                         indent=2, sort_keys=True))
    else:
        print(f"Pruned {len(pruned)} package(s), {kept} kept.")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    """Get, set, or list NUPM configuration values.

    Config is read from (in priority order):
      1. CLI flags / env vars
      2. ``NOVIUM_CONFIG`` env var (explicit path)
      3. ``./nupm.conf`` (project-local)
      4. ``~/.config/nupm/nupm.conf`` (XDG)
      5. ``~/.novium/nupm.conf`` (legacy)
    """
    from .config import DEFAULTS, _candidate_paths, load_config

    action = args.action
    cfg = load_config()

    if action == "list":
        json_out = bool(getattr(args, "json", False))
        if json_out:
            print(json.dumps(dict(sorted(cfg.items())), indent=2, sort_keys=True))
            return 0
        print("NUPM configuration (effective values):")
        for key in sorted(cfg):
            print(f"  {key} = {cfg[key]!r}")
        print("\nConfig file candidates (first existing wins):")
        for path in _candidate_paths():
            marker = " (exists)" if path.is_file() else ""
            print(f"  {path}{marker}")
        return 0

    if action == "get":
        key = args.key
        if key not in DEFAULTS:
            print(f"nupm config get: unknown key '{key}'. "
                  f"Known keys: {', '.join(sorted(DEFAULTS))}", file=sys.stderr)
            return 2
        print(cfg.get(key, DEFAULTS[key]))
        return 0

    if action == "set":
        key = args.key
        value = args.value
        if key not in DEFAULTS:
            print(f"nupm config set: unknown key '{key}'. "
                  f"Known keys: {', '.join(sorted(DEFAULTS))}", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would set {key} = {value!r}")
            return 0
        # Determine target config file: project-local ./nupm.conf, else
        # XDG ~/.config/nupm/nupm.conf, else legacy ~/.novium/nupm.conf.
        target = Path.cwd() / "nupm.conf"
        if not target.parent.is_dir():
            target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file():
            xdg = Path.home() / ".config" / "nupm" / "nupm.conf"
            legacy = Path.home() / ".novium" / "nupm.conf"
            # Prefer an existing legacy config (or an existing legacy dir);
            # otherwise create the XDG path.
            target = legacy if (legacy.is_file() or legacy.parent.is_dir()) else xdg
            target.parent.mkdir(parents=True, exist_ok=True)
        # Coerce value to match the default's type when possible.
        default = DEFAULTS[key]
        if isinstance(default, bool):
            toml_value = "true" if str(value).strip().lower() in ("1", "true", "yes", "on") else "false"
        elif isinstance(default, int):
            toml_value = str(value)
        else:
            toml_value = f'"{value}"'
        line = f"{key} = {toml_value}\n"
        # Rewrite the file, replacing any existing line for this key.
        existing = ""
        if target.is_file():
            existing = target.read_text(encoding="utf-8")
        lines = existing.splitlines() if existing else []
        out_lines: list[str] = []
        replaced = False
        for ln in lines:
            stripped = ln.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k == key:
                    out_lines.append(line.rstrip("\n"))
                    replaced = True
                    continue
            out_lines.append(ln)
        if not replaced:
            out_lines.append(line.rstrip("\n"))
        from .filelog import snapshot

        snapshot(target, command="config.set")
        target.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        print(f"nupm config: set {key} = {value!r} in {target}")
        return 0

    print(f"nupm config: unknown action '{action}'.", file=sys.stderr)
    return 2


def _project_tarball_members(p_dir: Path) -> list[tuple[str, Path]]:
    """Collect files to include in a project export tarball."""
    members: list[tuple[str, Path]] = []
    for rel in ("novium.json", "novium.lock.json"):
        f = p_dir / rel
        if f.is_file():
            members.append((rel, f))
    novium_dir = p_dir / ".novium"
    if novium_dir.is_dir():
        for f in sorted(novium_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(p_dir).as_posix()
                members.append((rel, f))
    return members


def cmd_export(args: argparse.Namespace) -> int:
    """Export a project's manifest, lockfile, and locked packages into a
    portable tarball for air-gapped / offline deployment.

    The tarball contains novium.json, novium.lock.json, and every package
    currently installed under .novium/. On the target machine, run
    `nupm import <archive>` to restore everything.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    out = Path(args.out or p_dir / "novium-export.tar.gz")
    dry_run = bool(getattr(args, "dry_run", False))
    json_out = bool(getattr(args, "json", False))

    lock = Lockfile.load(p_dir)
    if not lock or not lock.packages:
        print("No packages locked. Run `nupm install` first.", file=sys.stderr)
        return 1

    members = _project_tarball_members(p_dir)
    if not dry_run:
        out.parent.mkdir(parents=True, exist_ok=True)

    exported: list[dict[str, str]] = []
    if dry_run:
        for rel, f in members:
            exported.append({"path": rel, "size": str(f.stat().st_size)})
            if not json_out:
                print(f"  [would] {rel}")
    else:
        with tarfile.open(str(out), "w:gz") as tar:
            for rel, f in members:
                tar.add(f, arcname=rel)
                exported.append({"path": rel, "size": str(f.stat().st_size)})
                if not json_out:
                    print(f"  [ok] {rel}")

    if json_out:
        print(json.dumps({"archive": str(out), "count": len(exported),
                          "files": exported, "dryRun": dry_run},
                         indent=2, sort_keys=True))
    else:
        print(f"Exported {len(exported)} file(s) to {out}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """Import a project export tarball created by `nupm export`.

    Restores novium.json, novium.lock.json, and all locked packages into
    the current project directory, then runs `nupm install` to ensure the
    environment is materialized.
    """
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    src = args.file
    if not src:
        print("nupm import: archive path required.",
              file=sys.stderr)
        return 2
    src_path = Path(src)
    if not src_path.is_file():
        print(f"nupm import: archive not found: {src_path}", file=sys.stderr)
        return 1

    json_out = bool(getattr(args, "json", False))
    dry_run = bool(getattr(args, "dry_run", False))

    import tarfile as _tarfile
    with _tarfile.open(src_path, "r:*") as tar:
        members = tar.getmembers()
        # Safety: reject absolute paths and path traversal.
        safe_members = []
        for m in members:
            name = m.name.replace("\\", "/")
            absolute = name.startswith("/") or (
                len(name) > 1 and name[1] == ":" and name[0].isalpha())
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if absolute or not parts or ".." in parts or m.issym() or m.islnk():
                if not json_out:
                    print(f"nupm import: rejecting unsafe archive member: {m.name}",
                          file=sys.stderr)
                return 1
            safe_members.append(m)

        if dry_run:
            if json_out:
                print(json.dumps({"archive": str(src_path),
                                  "members": [m.name for m in safe_members],
                                  "dryRun": True}, indent=2, sort_keys=True))
            else:
                print(f"Import dry-run: {len(safe_members)} member(s) in {src_path}")
                for m in safe_members:
                    print(f"  [would] {m.name}")
            return 0

        from .security import safe_extract_tar

        safe_extract_tar(src_path, p_dir)

    if not json_out:
        print(f"Imported {len(safe_members)} member(s) from {src_path} into {p_dir}")

    # Re-run install so the environment is materialized against the restored
    # manifest/lockfile.
    from .install import execute_install
    return execute_install(p_dir, registry_url=getattr(args, "registry", "") or "")


def _dir_size(path: Path) -> int:
    """Sum file sizes under a directory (no symlink following)."""
    if not path.is_dir():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def cmd_cache(args: argparse.Namespace) -> int:
    cache = PackageCache()
    if args.action == "du":
        from . import ux

        packages = cache.packages_dir
        largest: list[dict[str, Any]] = []
        if packages.is_dir():  # pragma: no branch
            for group in sorted(packages.iterdir()):
                if not group.is_dir():
                    continue
                for pkg in sorted(group.iterdir()):
                    if not pkg.is_dir():
                        continue
                    for ver in sorted(pkg.iterdir()):
                        if ver.is_dir():
                            largest.append({"name": pkg.name, "version": ver.name,
                                            "kind": group.name, "bytes": _dir_size(ver)})
        largest.sort(key=lambda item: item["bytes"], reverse=True)
        reclaim = cache.gc(dry_run=True).get("bytes", 0)
        data = {
            "root": str(cache.root),
            "total_bytes": _dir_size(cache.root),
            "packages_bytes": _dir_size(packages),
            "objects_bytes": _dir_size(cache.content.objects_dir),
            "downloads_bytes": _dir_size(cache.downloads_dir),
            "reclaimable_bytes": reclaim,
            "largest": largest[:max(0, getattr(args, "top", 10))],
        }
        if getattr(args, "json", False):
            print(json.dumps(data, indent=2, sort_keys=True))
            return 0
        print(f"Cache disk usage ({cache.root}):")
        print(f"  total:     {ux.human_bytes(data['total_bytes'])}")
        print(f"  packages:  {ux.human_bytes(data['packages_bytes'])}")
        print(f"  objects:   {ux.human_bytes(data['objects_bytes'])} (hardlink-shared)")
        print(f"  downloads: {ux.human_bytes(data['downloads_bytes'])}")
        print(f"  reclaimable by `nupm cache gc`: {ux.human_bytes(reclaim)}")
        if largest:
            print("Largest packages:")
            for item in data["largest"]:
                print(f"  {ux.human_bytes(item['bytes']):>9}  "
                      f"[{item['kind']}] {item['name']}@{item['version']}")
        return 0
    if args.action == "list":
        pkgs = cache.list_packages(kind=args.kind)
        print(f"Novium Global Package Cache ({cache.root}):")
        if not pkgs:
            print("  (Cache is empty)")
        for p in pkgs:
            print(f"  - [{p.kind}] {p.name} v{p.version} -> {p.path}")
    elif args.action == "objects":
        stats = cache.content.stats()
        mib = stats["bytes"] / (1024 * 1024)
        print(f"Content-addressed store ({cache.content.objects_dir}):")
        print(f"  {stats['count']} object(s), {mib:.2f} MiB (hardlink-shared)")
        print("  dedup: identical trees across projects/versions share one object")
    elif args.action == "gc":
        result = cache.gc(dry_run=getattr(args, "dry_run", False))
        verb = "would prune" if result["dryRun"] else "pruned"
        mib = result["bytes"] / (1024 * 1024)
        print(f"store GC: {verb} {result['removed']} unreferenced object(s) "
              f"({mib:.2f} MiB), kept {result['kept']}")
        if result["tmp_removed"]:
            print(f"  cleared {result['tmp_removed']} incomplete temp object(s)")
    elif args.action == "clean":
        count = cache.clean(dry_run=getattr(args, "dry_run", False), all=getattr(args, "all", False))
        verb = "would clean" if getattr(args, "dry_run", False) else "cleaned"
        print(f"{verb.capitalize()} {count} item(s) from global cache.")
    elif args.action == "share":
        import tarfile as _tarfile

        from .lockfile import Lockfile
        from .platform_tag import host_platform

        project = Path(getattr(args, "path", ".")).resolve()
        lock = Lockfile.load(project)
        if not lock or not lock.packages:
            print("nupm cache share: no locked packages to bundle", file=sys.stderr)
            return 1
        default_out = project / f"nupm-share-{host_platform()}.tar.gz"
        out = Path(getattr(args, "out", "") or default_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="nupm-share-") as td:
            stage = Path(td)
            (stage / "packages").mkdir()
            (stage / "objects").mkdir()
            digests: set[str] = set()
            for entry in lock.packages.values():
                source = cache.package_path(entry.name, entry.version, entry.kind)
                if not source.is_dir():
                    continue
                relative = Path("packages") / entry.kind / entry.name / str(entry.version)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, target, dirs_exist_ok=True)
                meta_path = source / ".novium-package.json"
                if meta_path.is_file():
                    try:
                        digest = str(json.loads(meta_path.read_text(encoding="utf-8"))
                                     .get("contentHash", ""))
                        if digest:
                            digests.add(digest)
                    except Exception:
                        pass
            for digest in sorted(digests):
                obj = cache.content.object_path(digest)
                if obj.is_dir():
                    target = stage / "objects" / digest[:2] / digest
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(obj, target, dirs_exist_ok=True)
            (stage / "share.json").write_text(json.dumps({
                "project": project.name,
                "platform": host_platform(),
                "packages": len(lock.packages),
                "objects": len(digests),
            }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            with _tarfile.open(out, "w:gz") as tar:
                for child in sorted(stage.iterdir()):
                    tar.add(child, arcname=child.name)
        size = out.stat().st_size / (1024 * 1024)
        print(f"shared bundle ({size:.2f} MiB, {len(lock.packages)} package(s)) -> {out}")
        print("Import it elsewhere with: nupm cache import <archive>")
    elif args.action == "export":
        from .platform_tag import host_platform

        default = Path.cwd() / f"novium-cache-{host_platform()}.tar.gz"
        out = Path(getattr(args, "out", "") or default)
        path = cache.export_archive(out)
        size = path.stat().st_size / (1024 * 1024)
        print(f"exported cache ({size:.2f} MiB) to {path}")
    elif args.action == "import":
        src = getattr(args, "file", "") or ""
        if not src:
            print("usage: nupm cache import <archive.tar.gz>", file=sys.stderr)
            return 2
        try:
            counts = cache.import_archive(src)
        except (FileNotFoundError, ValueError) as exc:
            print(f"nupm cache import: {exc}", file=sys.stderr)
            return 1
        print(f"imported cache: {counts['packages']} package(s), "
              f"{counts['objects']} object(s)")
    elif args.action == "verify":
        result = cache.verify(kind=args.kind)
        objects = cache.verify_objects()
        total = len(result["ok"]) + len(result["corrupt"]) + len(result["missing_meta"])
        print(f"Verifying integrity of {total} cached package(s) "
              f"and {len(objects['ok']) + len(objects['corrupt'])} object(s)...")
        for label in result["ok"]:
            print(f"  [ok] {label}")
        for label in result["missing_meta"]:
            print(f"  [unverifiable] {label}")
        for label in result["corrupt"]:
            print(f"  [CORRUPT] {label}")
        for digest in objects["corrupt"]:
            print(f"  [CORRUPT object] {digest}")
        if result["corrupt"] or objects["corrupt"]:
            return 1
        print("Cache verify complete: no corruption detected.")
    return 0


def _outdated_rows(p_dir: Path, registry_url: str) -> list[str]:
    """Rows describing which requirements could upgrade, for one project."""
    from .manifest import SemVer, VersionConstraint

    manifest = NoviumManifest.load(p_dir)
    cache = PackageCache()
    registry = PackageRegistry(registry_url)
    reg_index = _load_registry_index(registry)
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
            (v for v in (SemVer.try_parse(x) for x in avail if isinstance(x, str))
             if v is not None and c.satisfies(v)),
            reverse=True)
        if not satisfying:
            rows.append(f"  - {spec.kind}:{spec.name} {spec.requirement}: NO version satisfies")
            continue
        newest = satisfying[0]
        cur = locked.get(spec.name)
        cur_v = str(cur.version) if cur else "(not locked)"
        flag = "UP-TO-DATE" if cur and cur.version == newest else "UPDATE AVAILABLE"
        rows.append(f"  [{flag}] {spec.kind}:{spec.name}: locked {cur_v}, newest matching {newest}")
    return rows


def _print_update_digest(title: str, rows: list[str]) -> None:
    """Turn raw outdated rows into a small, actionable digest."""
    import re as _re

    updates: list[tuple[str, str]] = []
    for row in rows:
        match = _re.search(r"\[UPDATE AVAILABLE\] (\S+): .* newest matching (\S+)", row)
        if match:
            updates.append((match.group(1), match.group(2)))
    print(f"{title}: {len(updates)} update(s) available")
    if not updates:
        print("  Everything is current.")
        return
    print("  Run these to upgrade:")
    for spec, version in updates:
        name = spec.split(":", 1)[-1]
        print(f"    nupm add {name}@^{version}")


def cmd_outdated(args: argparse.Namespace) -> int:
    """Compare lockfile pins against registry/cache: what could upgrade?"""
    if getattr(args, "digest", False) and not getattr(args, "json", False):
        registry_url = args.registry or ""
        if getattr(args, "workspace", False):
            ws = WorkspaceManager(Path.cwd())
            all_rows: list[str] = []
            for mem in sorted(ws.members.values(), key=lambda m: m.key):
                if mem.path.is_dir():
                    all_rows.extend(_outdated_rows(mem.path, registry_url))
            _print_update_digest(f"Workspace ({len(ws.members)} member(s))", all_rows)
        else:
            manifest = NoviumManifest.load(Path.cwd())
            _print_update_digest(manifest.name, _outdated_rows(Path.cwd(), registry_url))
        return 0
    registry_url = args.registry or ""
    if getattr(args, "workspace", False):
        ws = WorkspaceManager(Path.cwd())
        per_member: dict[str, list[str]] = {}
        total = 0
        for mem in sorted(ws.members.values(), key=lambda m: m.key):
            if not mem.path.is_dir():
                continue
            rows = _outdated_rows(mem.path, registry_url)
            if rows:
                per_member[mem.key] = rows
                total += len(rows)
        if getattr(args, "json", False):
            print(json.dumps({"members": per_member}, indent=2, sort_keys=True))
            return 0
        for key, rows in per_member.items():
            print(f"{key}:")
            for r in rows:
                print(r)
        print(f"\nOutdated check across {len(ws.members)} member(s): "
              f"{total} requirement(s).")
        return 0

    p_dir = Path.cwd()
    manifest = NoviumManifest.load(p_dir)
    rows = _outdated_rows(p_dir, registry_url)
    if getattr(args, "json", False):
        print(json.dumps({"project": manifest.name, "rows": rows},
                         indent=2, sort_keys=True))
        return 0
    print(f"Outdated check for {manifest.name} ({len(rows)} requirement(s)):")
    for r in rows:
        print(r)
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """Project-level audit: manifest validity + lockfile coherence + advisories."""
    from .audit import AuditError, load_advisories, scan
    from .manifest import ManifestError

    p_dir = Path.cwd()
    json_out = bool(getattr(args, "json", False))
    problems: list[str] = []
    findings: list[dict[str, Any]] = []
    lines: list[str] = []
    try:
        m = NoviumManifest.load(p_dir)
        m.validate()
        lines.append(f"manifest {m.name}@{m.version}: OK")
    except ManifestError as exc:
        problems.append(f"manifest: {exc}")
    lock = Lockfile.load(p_dir)
    if lock is None:
        lines.append("no lockfile (run `nupm install` first)")
    else:
        lock_problems = lock.verify_checksums()
        for prob in lock_problems:
            problems.append(f"lockfile: {prob}")
        if not lock_problems:
            lines.append(f"lockfile: OK ({len(lock.packages)} package(s))")
        if not getattr(args, "no_vuln", False):
            try:
                advisories = load_advisories(getattr(args, "advisories", "") or "")
            except AuditError as exc:
                problems.append(f"advisories: {exc}")
            else:
                findings = scan(lock, advisories)
    ws = WorkspaceManager(p_dir)
    for f in ws.audit():
        if str(p_dir.resolve()) in str(f.location) or "manifest" in f.title.lower():
            problems.append(f"[{f.severity}] {f.title}: {f.details}")

    if json_out:
        print(json.dumps({
            "problems": problems,
            "vulnerabilities": findings,
        }, indent=2, sort_keys=True))
        return 1 if (problems or findings) else 0

    for line in lines:
        print(line)
    if findings:
        print(f"vulnerabilities: {len(findings)} advisory match(es):")
        for v in findings:
            fix = f" (fixed in {v['fixed']})" if v["fixed"] else ""
            print(f"  ! [{v['severity']}] {v['id']}: {v['package']}@{v['version']} "
                  f"{v['summary']}{fix}")
    else:
        print("vulnerabilities: none known.")
    if problems:
        print(f"audit: {len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
    if problems or findings:
        return 1
    print("audit: clean.")
    return 0


def _beta_notice() -> None:
    """Print a one-line beta warning for prerelease builds (stderr).

    Stable builds print nothing; --quiet/--json suppress it so machine
    output stays clean.
    """
    import re as _re
    import sys as _sys

    from . import __version__ as _version
    from . import ux

    if ux.flag("quiet") or ux.flag("json"):
        return
    if _re.search(r"(rc|alpha|beta|dev|a|b)\d", _version):
        print(f"nupm: beta build ({_version}) — expect rough edges; "
              "see docs/KNOWN-ISSUES.md", file=_sys.stderr)


def cmd_doctor(args: argparse.Namespace) -> int:
    """Environment doctor: cache root, registry reachability, toolchains.

    With --repair, automatically repairs missing or corrupt locked packages
    after the diagnostic check. With --json, emits structured output.
    """
    import json as _json
    import shutil as _shutil

    from . import onboard, theme, ux
    from .cache import PackageCache
    from .registry import PackageRegistry
    from .workspace import WorkspaceManager

    json_out = bool(getattr(args, "json", False))
    results: dict[str, Any] = {
        "ok": True,
        "action": "doctor",
        "cache_root": "",
        "cache_exists": False,
        "cached_packages": 0,
        "registry": "",
        "registry_reachable": None,
        "registry_package_count": 0,
        "tools": {},
        "python": {},
        "launchers": {},
        "powershell_policy": None,
        "workspace": {},
        "fixes_applied": False,
    }

    if theme.enabled() and not ux.flag("quiet") and not json_out:
        print(theme.header("NUPM doctor"))
    if not json_out:
        _beta_notice()

    cache = PackageCache()
    results["cache_root"] = str(cache.root)
    results["cache_exists"] = cache.root.is_dir()
    cached_packages = cache.list_packages()
    results["cached_packages"] = len(cached_packages)
    if not json_out:
        print(f"cache root: {cache.root} ({'exists' if cache.root.is_dir() else 'MISSING'})")
        print(f"packages: {len(cached_packages)} cached")

    reg_url = args.registry or os.environ.get("NOVIUM_REGISTRY", "") or "(none configured)"
    results["registry"] = reg_url
    if not json_out:
        print(f"registry: {reg_url}")
    if args.registry:
        try:
            idx = PackageRegistry(args.registry).load_index()
            pkgs = idx.get("packages", {})
            results["registry_reachable"] = True
            results["registry_package_count"] = len(pkgs)
            if not json_out:
                print(f"  reachable: {len(pkgs)} package(s) indexed")
        except Exception as exc:
            results["registry_reachable"] = False
            results["registry_error"] = str(exc)
            if not json_out:
                print(f"  UNREACHABLE: {exc}")
            return 1

    for tool in ("cmake", "ninja", "go", "cargo", "node"):
        found = _shutil.which(tool)
        results["tools"][tool] = found or None
        if not json_out:
            print(f"  tool {tool}: {found or 'NOT ON PATH'}")

    # Python detection and the PowerShell policy probe both spawn
    # subprocesses; run them concurrently so doctor stays fast on
    # Windows (each spawn is 100-400 ms there).
    from concurrent.futures import ThreadPoolExecutor

    _reqs = onboard.requirements()
    with ThreadPoolExecutor(max_workers=2) as _pool:
        _fut_python = _pool.submit(onboard.detect, _reqs["python"])
        _fut_policy = _pool.submit(onboard.powershell_execution_policy)
        python = _fut_python.result()
        policy = _fut_policy.result()
    python_path = python.get("path") or sys.executable
    python_version = f" {python['version']}" if python.get("version") else ""
    results["python"] = {
        "ok": bool(python.get("ok")),
        "path": python_path,
        "version": python.get("version", ""),
        "installed": bool(python.get("installed", False)),
    }
    if not json_out:
        if python.get("ok"):
            print(f"  tool python: {python_path}{python_version}")
        elif python.get("installed"):
            print(f"  tool python: {python_path}{python_version} (needs Python 3.10+)")
        else:
            print("  tool python: NOT ON PATH")

    scope = "global" if getattr(args, "global", False) else "user"
    launcher_dir = onboard.bin_dir(scope)
    state = "on PATH" if onboard.is_on_path(launcher_dir) else "NOT ON PATH"
    results["launchers"] = {"dir": str(launcher_dir), "on_path": state == "on PATH"}
    if not json_out:
        print(f"launchers: {launcher_dir} ({state})")
    if policy and policy != "n/a":
        results["powershell_policy"] = policy
        if not json_out:
            print(f"PowerShell policy: {policy}")

    ws = WorkspaceManager(Path.cwd())
    results["workspace"] = {"root": str(ws.root), "member_count": len(ws.members)}
    if not json_out:
        print(f"workspace: {ws.root} ({len(ws.members)} member(s))")

    if getattr(args, "fix", False):
        if not json_out:
            print("\nnupm doctor: applying safe fixes...")
        fix_rc = cmd_fix(argparse.Namespace(
            path=getattr(args, "path", "."), yes=True,
            registry=getattr(args, "registry", ""), jobs=getattr(args, "jobs", 8),
            json=getattr(args, "json", False), dry_run=getattr(args, "dry_run", False),
            offline=getattr(args, "offline", False), frozen=getattr(args, "frozen", False),
            no_source=getattr(args, "no_source", True),
            require_signature=getattr(args, "require_signature", False),
            publisher_key=getattr(args, "publisher_key", ""),
        ))
        results["fixes_applied"] = fix_rc == 0
        if fix_rc != 0:
            results["ok"] = False
        if json_out:
            print(_json.dumps(results))
        return fix_rc

    if getattr(args, "repair", False):
        print("\nnupm doctor: running repair check...")
        repair_args = argparse.Namespace(
            path=getattr(args, "path", "."),
            registry=getattr(args, "registry", ""),
            yes=getattr(args, "yes", False),
            no_verify=getattr(args, "no_verify", False),
            check=False,
            dry_run=getattr(args, "dry_run", False),
            json=getattr(args, "json", False),
            no_source=getattr(args, "no_source", False),
            jobs=getattr(args, "jobs", 8),
            require_signature=getattr(args, "require_signature", False),
            publisher_key=getattr(args, "publisher_key", ""),
            offline=getattr(args, "offline", False),
            frozen=getattr(args, "frozen", False),
            reinstall=False,
            interactive=getattr(args, "interactive", False),
            missing_only=getattr(args, "missing_only", False),
            to=getattr(args, "to", ""),
            from_file=getattr(args, "from_file", ""),
        )
        repair_rc = cmd_repair(repair_args)
        results["fixes_applied"] = repair_rc == 0
        if repair_rc != 0:
            results["ok"] = False
        if json_out:
            print(_json.dumps(results))
        return repair_rc

    if json_out:
        print(_json.dumps(results))
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    """Validate (and optionally print) the novium.json in --path."""
    from .manifest import ManifestError

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    try:
        m = NoviumManifest.load(p_dir)
        m.validate()
    except ManifestError as exc:
        from . import ux
        from .troll import trollify

        print(trollify(f"manifest INVALID in {p_dir}: {exc}"), file=sys.stderr)
        ux.hint("nupm init --force   (or fix novium.json)")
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

    software = getattr(args, "software", None)
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            print(f"nupm stress: unknown software '{software}'", file=sys.stderr)
            return 1
        p_dir = resolved
    else:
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
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would run the universal stress framework in {tf_dir}")
        return 0
    if not (tf_dir / "universal_stress").is_dir():
        print("stress framework not found (Novium Test framework/universal_stress missing)",
              file=sys.stderr)
        return 1
    cmd = [sys.executable, "-m", "universal_stress", "--tier", args.tier]
    # Baseline gating: the framework validates that both flags are present, so
    # reject a half-specified gate here with a clearer message. Resolve the
    # report path against the caller's cwd because the framework runs from tf_dir.
    baseline = (getattr(args, "baseline", "") or "").strip()
    gate_severity = (getattr(args, "gate_severity", "") or "").strip()
    if bool(baseline) != bool(gate_severity):
        print("nupm stress: --baseline and --gate-severity must be used together", file=sys.stderr)
        return 2
    if baseline:
        baseline_path = Path(baseline)
        if not baseline_path.is_absolute():
            baseline_path = (Path.cwd() / baseline_path).resolve()
        cmd += ["--baseline", str(baseline_path), "--gate-severity", gate_severity]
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
    if getattr(args, "dry_run", False) and args.action in ("sync", "install", "build"):
        print(f"[dry-run] would {args.action} workspace members in {ws.root}")
        return 0
    if args.action == "link":
        linked: list[str] = []
        for member in sorted(ws.members.values(), key=lambda m: m.key):
            manifest = member.manifest
            if manifest is None or not member.path.is_dir():
                continue
            linked.append(f"{manifest.name}@{manifest.version} -> {member.path}")
        if not linked:
            print("No workspace members with manifests to link.")
            return 1
        print("Workspace local links (used during dependency resolution):")
        for line in linked:
            print(f"  {line}")
        print("Tip: run `nupm workspace install` to materialize them.")
        return 0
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
    elif args.action == "install":
        from .install import execute_install
        selected = [m.strip() for m in (getattr(args, "members", "") or "").split(",")
                    if m.strip()]
        if getattr(args, "member", None):
            selected.append(args.member)
        if not selected:
            selected = [k for k, m in ws.members.items() if m.path.is_dir()]
        unknown = [k for k in selected if k not in ws.members]
        if unknown:
            print(f"nupm workspace install: unknown member(s): {', '.join(unknown)}",
                  file=sys.stderr)
            return 1
        frozen = bool(getattr(args, "frozen", False))
        offline = bool(getattr(args, "offline", False))
        target = getattr(args, "target", "") or ""
        jobs = int(getattr(args, "jobs", 8) or 8)
        failed_members: list[str] = []
        for key in selected:
            member = ws.members[key]
            if not member.path.is_dir():
                print(f"  [SKIP] {key}: directory missing")
                continue
            print(f"  [{key}] installing in {member.path}", flush=True)
            rc = execute_install(member.path, frozen=frozen, offline=offline,
                                 target=target, jobs=jobs)
            if rc != 0:
                failed_members.append(key)
                print(f"  [FAIL] {key}: rc={rc}")
            else:
                print(f"  [OK]   {key}")
        if failed_members:
            print(f"nupm workspace install: failed member(s): "
                  f"{', '.join(failed_members)}", file=sys.stderr)
            return 1
        print(f"Workspace install complete ({len(selected)} member(s)).")
    elif args.action == "graph":
        edges = ws.member_graph()
        sys.stdout.write(ws._render_graph(edges, getattr(args, "format", "dot") or "dot"))
    elif args.action == "build":
        members = [m.strip() for m in (getattr(args, "members", "") or "").split(",") if m.strip()]
        if getattr(args, "member", None):
            members.append(args.member)
        elif not members:
            members = list(ws.members)
        unknown = [m for m in members if m not in ws.members]
        if unknown:
            print(f"nupm workspace build: unknown member(s): {', '.join(unknown)}",
                  file=sys.stderr)
            return 1
        target = "entire Novium stack" if len(members) == len(ws.members) \
            else f"{len(members)} member(s): {', '.join(members)}"
        print(f"Building {target} in dependency order (profile: {args.profile})...")
        order = ws.topo_order()
        ordered = [m for m in order if m in members]
        ordered += [m for m in members if m not in ordered]
        results = ws.build_selected(ordered, profile=args.profile)
        failed = False
        for key, r in results.items():
            status = "PASS" if r.success else "FAIL"
            if not r.success:
                failed = True
            print(f"  [{status}] {key} ({r.system}): rc={r.returncode}")
            if not r.success:
                print(f"       {r.output[:200]}")
        return 1 if failed else 0
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    reg_dir = Path(args.dir or Path.home() / ".novium" / "local-registry").resolve()
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would serve {reg_dir} on http://{args.host}:{args.port}")
        return 0
    mapping = None
    if getattr(args, "upnp", False):
        from .share import upnp_map_port, upnp_remove_mapping
        mapping = upnp_map_port(int(args.port))
        if mapping["ok"]:
            where = mapping["external_ip"] or "<router public IP>"
            print(f"nupm serve: UPnP mapping active - reachable at "
                  f"http://{where}:{args.port} (lease 1h)")
        else:
            print(f"nupm serve: UPnP unavailable ({mapping['error']}); "
                  f"LAN-only unless you port-forward {args.port}", file=sys.stderr)
            mapping = None
    try:
        PackageRegistry.serve(reg_dir, host=args.host, port=args.port)
    finally:
        if mapping is not None:
            from .share import upnp_remove_mapping
            upnp_remove_mapping(str(mapping.get("service_url", "")), int(args.port))
    return 0


def _fetch_is_dir_target(out: str) -> bool:
    """True when ``--out`` denotes a directory rather than a target filename."""
    if not out:
        return False
    if out.endswith(("/", "\\")):
        return True
    return Path(out).is_dir()


def cmd_fetch(args: argparse.Namespace) -> int:
    """Download files from URLs (``nupm fetch``): resumable, checksum-verified."""
    from . import downloader, ux

    urls: list[str] = list(getattr(args, "urls", []) or [])
    per_url: dict[str, dict[str, str]] = {}

    manifest = getattr(args, "from_file", "")
    if manifest:
        try:
            lines = Path(manifest).read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            print(f"nupm fetch: cannot read manifest {manifest}: {exc}", file=sys.stderr)
            return 2
        for _number, raw in enumerate(lines, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            url = parts[0]
            dest = ""
            checksum = ""
            for token in parts[1:]:
                if re.fullmatch(r"[0-9A-Fa-f]{32,128}", token):
                    checksum = token
                elif not dest:
                    dest = token
            per_url[url] = {"dest": dest, "checksum": checksum}
            urls.append(url)

    if not urls:
        print("nupm fetch: at least one URL is required (or use --from FILE)",
              file=sys.stderr)
        return 2

    algo = args.algo
    expected = (args.sha256 or args.checksum or "").strip()
    if args.sha256:
        algo = "sha256"
    if expected and len(urls) != 1:
        print("nupm fetch: --checksum/--sha256 requires exactly one URL "
              "(use --from for per-file checksums)", file=sys.stderr)
        return 2

    if getattr(args, "background", False):
        from .jobs import create_job

        if getattr(args, "stdout", False):
            print("nupm fetch: --stdout cannot be used with --background",
                  file=sys.stderr)
            return 2
        job_id = create_job("fetch", {
            "urls": urls, "out": args.out or "", "from_file": manifest,
            "checksum": args.checksum, "sha256": args.sha256, "algo": algo,
            "jobs": args.jobs, "timeout": args.timeout,
            "max_bytes": args.max_bytes, "no_resume": args.no_resume,
            "json_out": bool(args.json),
        })
        print(f"nupm: queued fetch as job {job_id}")
        ux.hint(f"nupm job status {job_id}")
        return 0

    if args.stdout:
        if len(urls) != 1:
            print("nupm fetch: --stdout requires exactly one URL", file=sys.stderr)
            return 2
        try:
            written = downloader.download_to_stream(
                urls[0], timeout=args.timeout,
                max_bytes=(args.max_bytes or None),
                expected_hash=expected, algorithm=algo)
        except Exception as exc:
            print(f"nupm fetch: {exc}", file=sys.stderr)
            return 1
        print(f"nupm fetch: streamed {written} byte(s)", file=sys.stderr)
        return 0

    out_arg = args.out or ""

    def _dest_preview(url: str) -> Path:
        entry = per_url.get(url, {})
        if entry.get("dest"):
            target = Path(entry["dest"])
            if not target.is_absolute() and out_arg:
                target = Path(out_arg) / target
            return target
        if len(urls) == 1 and out_arg and not _fetch_is_dir_target(out_arg):
            return Path(out_arg)
        directory = Path(out_arg) if out_arg else Path.cwd()
        return directory / downloader.guess_filename(url)

    if bool(getattr(args, "dry_run", False)):
        for url in urls:
            print(f"[dry-run] would download {url} -> {_dest_preview(url)}")
        return 0

    def _dest(url: str) -> Path:
        entry = per_url.get(url, {})
        if entry.get("dest"):
            target = Path(entry["dest"])
            if not target.is_absolute() and out_arg:
                target = Path(out_arg) / target
            target.parent.mkdir(parents=True, exist_ok=True)
            return target
        if len(urls) == 1 and out_arg and not _fetch_is_dir_target(out_arg):
            return Path(out_arg)
        directory = Path(out_arg) if out_arg else Path.cwd()
        directory.mkdir(parents=True, exist_ok=True)
        return directory / downloader.guess_filename(url)

    def _hash_for(url: str) -> str:
        return per_url.get(url, {}).get("checksum") or expected

    kwargs: dict[str, Any] = {
        "expected_hash": expected,
        "algorithm": algo,
        "resume": not args.no_resume,
        "timeout": args.timeout,
        "max_bytes": (args.max_bytes or None),
    }
    progress: dict[str, ux.Progress] = {}
    started = time.monotonic()

    def _progress_for(url: str):
        reporter = ux.Progress(downloader.guess_filename(url) or url[-24:])
        progress[url] = reporter
        return reporter

    targets = [(url, _dest(url)) for url in urls]
    if len(targets) > 1 and args.jobs > 1:
        outcomes = downloader.download_many(
            targets, jobs=args.jobs,
            progress_factory=None if args.json else _progress_for,
            kwargs_for=lambda url: {"expected_hash": _hash_for(url)}, **kwargs)
    else:
        outcomes = {}
        for url, target_path in targets:
            local = dict(kwargs)
            local["expected_hash"] = _hash_for(url)
            if not args.json:
                local["progress"] = _progress_for(url)
            try:
                outcomes[url] = downloader.download(url, target_path, **local)
            except Exception as exc:
                outcomes[url] = exc
    for reporter in progress.values():
        reporter.finish()

    ok_count = sum(1 for o in outcomes.values() if not isinstance(o, Exception))
    total_bytes = sum(o.size for o in outcomes.values()
                      if not isinstance(o, Exception))
    if not args.json:
        ux.note(f"nupm fetch: {ok_count}/{len(outcomes)} file(s), "
                f"{ux.human_bytes(total_bytes)} in {ux.seconds(started)}")

    if args.json:
        payload: list[dict[str, Any]] = []
        for url, outcome in outcomes.items():
            if isinstance(outcome, Exception):
                payload.append({"url": url, "ok": False, "error": str(outcome)})
            else:
                payload.append({"url": url, "ok": True, **outcome.to_dict()})
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 1 if any(isinstance(o, Exception) for o in outcomes.values()) else 0

    failed = False
    for url, outcome in outcomes.items():
        if isinstance(outcome, Exception):
            failed = True
            print(f"  FAILED {url}: {outcome}", file=sys.stderr)
        else:
            note = " (resumed)" if outcome.resumed_from else ""
            print(f"  -> {outcome.path} ({outcome.size} bytes, "
                  f"{outcome.algorithm}={outcome.digest[:16]}...){note}")
    return 1 if failed else 0


def cmd_index(args: argparse.Namespace) -> int:
    """Query an upstream ecosystem index (PyPI / crates.io) and translate it."""
    from . import indexes

    ecosystem = args.ecosystem
    name = args.package
    version = args.version or None
    want_all = getattr(args, "all", False)

    try:
        if ecosystem == "pypi":
            pypi = indexes.PyPIIndex()
            if want_all:
                return _show_index(ecosystem, name, pypi.index(name), args.json)
            entry = pypi.release(name, version)
        elif ecosystem == "crates":
            crates = indexes.CratesIndex()
            if want_all:
                return _show_index(
                    ecosystem, name,
                    crates.index(name, version, with_dependencies=not args.no_deps),
                    args.json)
            entry = crates.release(
                name, version, with_dependencies=not args.no_deps)
        else:
            print(f"nupm index: unknown ecosystem {ecosystem!r}", file=sys.stderr)
            return 2
    except indexes.IndexClientError as exc:
        print(f"nupm index: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(entry, indent=2, sort_keys=True))
        return 0

    print(f"{ecosystem}:{entry['kind']} {name}@{entry['version']}")
    if entry.get("source"):
        print(f"  source: {entry['source']}")
    if entry.get("checksum"):
        print(f"  sha256: {entry['checksum']}")
    arts = entry.get("artifacts") or []
    if arts:
        print(f"  artifacts: {len(arts)} "
              f"({', '.join(sorted({str(a.get('kind', '?')) for a in arts}))})")
    deps = entry.get("dependencies") or {}
    if deps:
        print(f"  dependencies: {len(deps)}")
        for dep_name, req in sorted(deps.items()):
            print(f"    - {dep_name} {req}")
    return 0


def _show_index(ecosystem: str, name: str,
                versions: dict[str, Any], as_json: bool) -> int:
    """Render the ``--all`` version listing (human-readable or JSON)."""
    from .manifest import SemVer

    def key(ver: str) -> tuple[int, SemVer, str]:
        parsed = SemVer.try_parse(ver)
        return (0 if parsed is None else 1, parsed or SemVer(), ver)

    ordered = sorted(versions, key=key, reverse=True)
    if as_json:
        payload = {ver: versions[ver] for ver in ordered}
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    print(f"{ecosystem}:{name} ({len(ordered)} version(s))")
    for ver in ordered:
        source = versions[ver].get("source", "")
        deps = len(versions[ver].get("dependencies") or {})
        suffix = f"  [{deps} dep(s)]" if deps else ""
        print(f"  {ver}  {source}{suffix}")
    return 0


def cmd_export_cdeps(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    nodes: list[ResolvedNode] = []
    if lock:
        for key, entry in lock.packages.items():
            # Lock keys are "kind:name"; the node name must be the bare
            # package name (a colon is illegal in Windows path segments
            # built from it downstream).
            bare_name = entry.name or key.split(":", 1)[-1]
            nodes.append(ResolvedNode(
                name=bare_name,
                version=entry.version,
                kind=entry.kind or key.split(":", 1)[0],
                source=entry.source,
                checksum=entry.checksum,
                dependencies=entry.dependencies,
                options=entry.options,
            ))
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would generate {p_dir / '.novium-cdeps.json'} "
              f"from {len(nodes)} locked package(s)")
        return 0
    handler = get_handler("cabi")
    handler.post_install(p_dir, nodes)
    print(f"Generated {p_dir / '.novium-cdeps.json'}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    name = args.package
    # Lazy import: only the registry branch needs SemVer.
    from .manifest import SemVer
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
        # Package health: maintenance + advisory status.
        print("  Health:")
        released = meta.get("released") or meta.get("published") or ""
        if released:
            print(f"    Last release: {released}")
        maintainers = meta.get("maintainers") or meta.get("maintainer") or ""
        if maintainers:
            print(f"    Maintainers:  {maintainers}")
        advisory = meta.get("advisory") or meta.get("vulnerability") or ""
        if advisory:
            print(f"    Advisory:     {advisory}")
        else:
            print("    Advisory:     none known")
        return 0

    # --registry: look the package up in the remote/local registry index.
    registry_url = getattr(args, "registry", "") or ""
    if registry_url:
        try:
            registry = PackageRegistry(registry_url)
            versions = registry.get_package_versions(name)
        except Exception as exc:
            print(f"nupm info: could not query registry {registry_url!r}: {exc}",
                  file=sys.stderr)
            return 1
        if not versions:
            print(f"Package '{name}' not found in registry {registry_url}.", file=sys.stderr)
            return 1
        latest_ver = max((SemVer.parse(v) for v in versions if SemVer.try_parse(v)),
                         default=None)
        print(f"Package (registry {registry_url}): {name}")
        print(f"  Versions: {', '.join(sorted(versions, key=lambda v: str(SemVer.try_parse(v) or '0.0.0'), reverse=True))}")
        if latest_ver:
            print(f"  Latest:   {latest_ver}")
        for ver, meta in sorted(versions.items()):
            if not isinstance(meta, dict):
                continue
            print(f"  {ver}:")
            if meta.get("kind"):
                print(f"    Kind:        {meta['kind']}")
            if meta.get("description"):
                print(f"    Description: {meta['description']}")
            if meta.get("dependencies"):
                print("    Dependencies:")
                for d_name, d_req in meta["dependencies"].items():
                    print(f"      - {d_name} ({d_req})")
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
            print("  Health:")
            print("    Advisory:     none known (not in registry cache)")
            return 0

    print(f"Package '{name}' not found in cache or local project.", file=sys.stderr)
    print(trollify(f"Tip: try 'nupm joke' - {random_joke()}"), file=sys.stderr)
    return 1


def cmd_tree(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    lock = Lockfile.load(p_dir)
    if getattr(args, "json", False):
        rows = []
        if lock and lock.packages:
            direct = {d.name for d in m.all_dependencies()}
            for key, entry in sorted(lock.packages.items()):
                rows.append({
                    "name": entry.name or key.split(":", 1)[-1],
                    "kind": entry.kind,
                    "version": str(entry.version),
                    "direct": (entry.name or key.split(":", 1)[-1]) in direct,
                    "dependencies": sorted(entry.dependencies),
                })
        print(json.dumps({"root": m.name, "version": str(m.version),
                          "packages": rows}, indent=2, sort_keys=True))
        return 0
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
    reasons: list[dict[str, Any]] = []

    if target in direct_names:
        d = direct_names[target]
        reasons.append({"type": "direct", "kind": d.kind,
                        "requirement": d.requirement})
        found_reasons.append(f"Direct dependency in novium.json ([{d.kind}] requirement: {d.requirement})")

    if lock and lock.packages:
        for p_name, entry in lock.packages.items():
            if target in entry.dependencies:
                req = entry.dependencies[target]
                reasons.append({
                    "type": "dependency",
                    "name": entry.name or p_name.split(":", 1)[-1],
                    "version": str(entry.version),
                    "kind": entry.kind,
                    "requirement": req,
                })
                found_reasons.append(f"Dependency of [{entry.kind}] {p_name} v{entry.version} (requirement: {req})")

    if not found_reasons:
        if getattr(args, "json", False):
            print(json.dumps({"package": target, "present": False,
                              "reasons": []}, indent=2, sort_keys=True))
        else:
            print(f"'{target}' is not required by any manifest dependency "
                  f"or locked package.")
        return 1

    if getattr(args, "json", False):
        print(json.dumps({"package": target, "present": True,
                          "reasons": reasons}, indent=2, sort_keys=True))
        return 0

    print(f"Why '{target}' is present in {p_dir.name}:")
    for r in found_reasons:
        print(f"  -> {r}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    lock = Lockfile.load(p_dir)
    json_out = bool(getattr(args, "json", False))
    if not lock or not lock.packages:
        if json_out:
            print(json.dumps({"ok": True, "checked": 0, "issues": 0,
                              "problems": []}, indent=2, sort_keys=True))
        else:
            print("No packages locked. Nothing to verify.")
        return 0

    print(f"Verifying integrity of {len(lock.packages)} package(s) in {p_dir.name}...")
    problems = lock.verify_checksums()
    problem_rows: list[dict[str, str]] = [
        {"kind": "lockfile", "detail": prob} for prob in problems]
    for prob in problems:
        print(f"  [LOCKFILE] {prob}")
    issues = len(problems)
    from .cache import local_store_dir

    for name, entry in sorted(lock.packages.items()):
        # Packages live under .novium/packages/<name>/<version>, not under the
        # kind-qualified lockfile key ("lang:<name>").
        folder = local_store_dir(p_dir, entry.kind, entry.name, entry.version)
        if not folder.is_dir():
            print(f"  [MISSING] [{entry.kind}] {name} v{entry.version} not found at {folder}")
            problem_rows.append({"kind": "missing", "name": name,
                                 "detail": str(folder)})
            issues += 1
            continue

        pkg_json = folder / ".novium-package.json"
        if not pkg_json.is_file():
            print(f"  [CORRUPT] [{entry.kind}] {name} v{entry.version} is missing .novium-package.json")
            problem_rows.append({"kind": "corrupt", "name": name,
                                 "detail": ".novium-package.json missing"})
            issues += 1
            continue

        try:
            meta = json.loads(pkg_json.read_text(encoding="utf-8"))
            if entry.checksum and meta.get("checksum") and entry.checksum != meta.get("checksum"):
                print(f"  [CHECKSUM MISMATCH] [{entry.kind}] {name}: expected {entry.checksum}, got {meta.get('checksum')}")
                problem_rows.append({"kind": "checksum", "name": name,
                                     "detail": f"expected {entry.checksum}, "
                                               f"got {meta.get('checksum')}"})
                issues += 1
        except Exception as e:
            print(f"  [ERROR] [{entry.kind}] {name}: {e}")
            problem_rows.append({"kind": "error", "name": name,
                                 "detail": str(e)})
            issues += 1
    if json_out:
        print(json.dumps({"ok": issues == 0, "checked": len(lock.packages),
                          "issues": issues, "problems": problem_rows},
                         indent=2, sort_keys=True))
    elif issues == 0:
        print("All installed packages verified and match lockfile.")
    else:
        print(f"Verification completed with {issues} issue(s) detected.", file=sys.stderr)
    return 0 if issues == 0 else 1


def cmd_clean(args: argparse.Namespace) -> int:
    from .smart import _run_shell, declared_task

    software = getattr(args, "software", None)
    dry_run = bool(getattr(args, "dry_run", False))
    p_dir = Path.cwd()
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            print(f"nupm clean: unknown software '{software}'", file=sys.stderr)
            return 1
        p_dir = resolved
        declared = declared_task(p_dir, "clean")
        if declared and not getattr(args, "all", False):
            print(f"nupm clean: targeting workspace member '{software}' -> {p_dir}")
            return _run_shell(declared, p_dir)
    novium_dir = p_dir / ".novium"
    cleaned: list[str] = []
    would_clean: list[str] = []

    if args.all:
        targets = [(novium_dir, str(novium_dir)),
                   (p_dir / "novium.lock.json", "novium.lock.json"),
                   (p_dir / ".novium-cdeps.json", ".novium-cdeps.json")]
    else:
        targets = []
        if novium_dir.is_dir():
            for sub in novium_dir.iterdir():
                if sub.is_dir() and sub.name in ("packages", "models", "datasets", "crates", "python", "skills", "hardware"):
                    targets.append((sub, str(sub)))

    for target, label in targets:
        if dry_run:
            if target.is_dir() or target.is_file():
                would_clean.append(label)
        else:
            from .filelog import snapshot

            if target.is_file():
                snapshot(target, command="clean")
            elif target.is_dir():
                for f in sorted(target.rglob("*")):
                    if f.is_file() and f.suffix in (".json", ".cmd", ".ps1",
                                                    ".sh", ".conf", ".txt"):
                        snapshot(f, command="clean")
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                cleaned.append(label)
            elif target.is_file():
                target.unlink(missing_ok=True)
                cleaned.append(label)

    if dry_run:
        if would_clean:
            print(f"Would clean {len(would_clean)} directory/file path(s):")
            for c in would_clean:
                print(f"  - {c}")
        else:
            print("Nothing to clean.")
    elif cleaned:
        print(f"Cleaned {len(cleaned)} directory/file path(s):")
        for c in cleaned:
            print(f"  - {c}")
    else:
        print("Nothing to clean.")
    return 0


GIT_IGNORE_ENTRIES: list[str] = [
    "# Novium Universal Package Manager",
    ".novium/",
    "vendor/",
    "dist/",
    "*.nupkg",
    "",
]


def cmd_git(args: argparse.Namespace) -> int:
    """Git cooperation: manage .gitignore and check tracking status.

    Helps keep generated Novium artifacts out of version control while
    tracking the manifest and lockfile.
    """
    import subprocess as _subprocess

    action = args.action
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    gitignore = p_dir / ".gitignore"

    if action == "ignore":
        existing = ""
        if gitignore.is_file():
            existing = gitignore.read_text(encoding="utf-8")
        if "# Novium Universal Package Manager" in existing:
            print("nupm git ignore: .gitignore already contains Novium entries.")
            return 0
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would add Novium entries to {gitignore}")
            return 0
        from .filelog import snapshot

        snapshot(gitignore, command="git.ignore")
        with gitignore.open("a", encoding="utf-8") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")
            fh.write("\n".join(GIT_IGNORE_ENTRIES))
        print(f"nupm git ignore: added Novium entries to {gitignore}")
        return 0

    if action == "status":
        try:
            _subprocess.run(["git", "--version"], capture_output=True, check=True)
        except (FileNotFoundError, _subprocess.CalledProcessError):
            print("nupm git status: git not available.", file=sys.stderr)
            return 1
        result = _subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, cwd=p_dir)
        if result.returncode != 0:
            print(f"nupm git status: not a git repository in {p_dir}", file=sys.stderr)
            return 1
        print(f"Git root: {result.stdout.strip()}")
        for rel in ("novium.json", "novium.lock.json", ".novium/", "vendor/", "dist/"):
            target = p_dir / rel
            if not target.exists():
                print(f"  {rel}: (not present)")
                continue
            ignored = _subprocess.run(
                ["git", "check-ignore", rel], capture_output=True, text=True, cwd=p_dir
            ).returncode == 0
            tracked = _subprocess.run(
                ["git", "ls-files", "--error-unmatch", rel], capture_output=True,
                text=True, cwd=p_dir
            ).returncode == 0
            status = "tracked" if tracked else ("ignored" if ignored else "untracked")
            print(f"  {rel}: {status}")
        return 0

    if action == "init":
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would init git in {p_dir} and add Novium entries")
            return 0
        result = _subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, cwd=p_dir)
        if result.returncode != 0:
            _subprocess.run(["git", "init"], cwd=p_dir, check=True)
            print(f"nupm git init: initialized git repository in {p_dir}")
        else:
            print(f"nupm git init: git repository already exists in {p_dir}")

        existing = ""
        if gitignore.is_file():
            existing = gitignore.read_text(encoding="utf-8")
        if "# Novium Universal Package Manager" not in existing:
            with gitignore.open("a", encoding="utf-8") as fh:
                if existing and not existing.endswith("\n"):
                    fh.write("\n")
                fh.write("\n".join(GIT_IGNORE_ENTRIES))
            print(f"nupm git ignore: added Novium entries to {gitignore}")

        manifest = p_dir / "novium.json"
        if manifest.is_file():
            _subprocess.run(["git", "add", str(manifest)], cwd=p_dir, check=True)
            _subprocess.run(["git", "add", str(gitignore)], cwd=p_dir, check=True)
            # --no-gpg-sign + -c commit.gpgsign=false: a global
            # `commit.gpgsign` with a passphrase-protected key would block
            # this automated commit on a PIN prompt forever.
            commit = _subprocess.run(
                ["git", "commit", "--no-gpg-sign",
                 "-c", "commit.gpgsign=false", "-m",
                 "chore(nupm): add novium.json and .gitignore"],
                cwd=p_dir, capture_output=True, text=True, timeout=60)
            if commit.returncode == 0:
                print("nupm git init: committed novium.json and .gitignore")
            else:
                print(f"nupm git init: commit skipped ({commit.stderr.strip()})")
        return 0

    print(f"nupm git: unknown action '{action}'.", file=sys.stderr)
    return 2


def cmd_runtime(args: argparse.Namespace) -> int:
    """Manage Novium runtime toolchains (version manager).

    Install, list, switch, and query Novium runtimes (novium-lang,
    novium-runtime, novium-compiler, novium-emulator) versioned alongside NUPM.
    """
    from .runtime import (
        get_active_runtime,
        install_runtime,
        list_runtimes,
        remove_runtime,
        use_runtime,
    )

    action = args.action
    if action in ("install", "use", "remove") and bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would {action} runtime "
              f"{getattr(args, 'name', '')}@{getattr(args, 'version', '')}")
        return 0
    if action == "install":
        name = args.name
        version = args.version
        source = args.source
        kind = args.kind
        try:
            entry = install_runtime(name, version, source, kind=kind,
                                    set_active=bool(getattr(args, "active", False)))
        except ValueError as exc:
            print(f"nupm runtime install: {exc}", file=sys.stderr)
            return 1
        marker = " (active)" if entry.active else ""
        print(f"Installed runtime {entry.kind}:{entry.name}@{entry.version}{marker} "
              f"-> {entry.path}")
        return 0

    if action == "list":
        active_only = bool(getattr(args, "active", False))
        entries = list_runtimes(active_only=active_only)
        if not entries:
            print("No runtimes installed.")
            print("  Install one with: nupm runtime install <name>@<version> <path|url>")
            return 0
        print("Installed runtimes:")
        for e in entries:
            mark = " * " if e.active else "   "
            print(f"{mark}{e.kind}:{e.name}@{e.version} -> {e.path} "
                  f"(checksum {e.checksum[:12]}...)")
        return 0

    if action == "use":
        name = args.name
        version = args.version
        kind = args.kind
        try:
            entry = use_runtime(name, version, kind)
        except ValueError as exc:
            print(f"nupm runtime use: {exc}", file=sys.stderr)
            return 1
        print(f"Active runtime: {entry.kind}:{entry.name}@{entry.version} -> {entry.path}")
        return 0

    if action == "current":
        active_entry = get_active_runtime()
        if active_entry is None:
            print("No active runtime.")
            print("  Set one with: nupm runtime use <name>@<version>")
            return 1
        print(f"Active runtime: {active_entry.kind}:{active_entry.name}@{active_entry.version} -> {active_entry.path}")
        print(f"  Checksum: {active_entry.checksum}")
        print(f"  Installed: {active_entry.installed_at}")
        return 0

    if action == "remove":
        name = args.name
        version = args.version
        kind = args.kind
        if remove_runtime(name, version, kind):
            print(f"Removed runtime {kind}:{name}@{version}.")
            return 0
        print(f"Runtime {kind}:{name}@{version} not installed.", file=sys.stderr)
        return 1

    print(f"nupm runtime: unknown action '{action}'.", file=sys.stderr)
    return 2


def cmd_x(args: argparse.Namespace) -> int:
    """One-off execution: run a package without installing it to the project.

    Resolves and fetches the package into a temporary cache location, then
    executes its entrypoint with the supplied args. The project's novium.json
    and lockfile are left untouched.
    """
    import os as _os
    import subprocess as _subprocess
    import tempfile as _tempfile

    from .cache import local_store_dir
    from .handlers import get_handler
    from .install import (
        _apply_dependency,
        execute_install,
        is_url_spec,
        parse_package_spec,
    )
    from .lockfile import LockEntry, Lockfile
    from .manifest import NoviumManifest, SemVer
    from .resolver import ResolvedNode
    from .security import safe_join

    spec_str = args.package
    extra = list(args.extra or [])

    if bool(getattr(args, "dry_run", False)):
        suffix = f" (args: {' '.join(extra)})" if extra else ""
        print(f"[dry-run] would fetch and run {spec_str}{suffix}")
        return 0

    # --- Novium ecosystem shortcut x-specs --------------------------------
    # `nupm x agent-skill` / `dataset-compiler` / `agent-improve` resolve
    # straight from the sibling workspace projects (no project install).
    if spec_str in _NOVIUM_ECOSYSTEM_SPECS:
        _kind, _project_name = _NOVIUM_ECOSYSTEM_SPECS[spec_str]
        if spec_str == "agent-improve":
            # Run both one-off; report combined rc.
            rc1 = _x_novium_ecosystem_spec("agent-skill", args, extra)
            rc2 = _x_novium_ecosystem_spec("dataset-compiler", args, extra)
            return 0 if (rc1 == 0 and rc2 == 0) else 1
        return _x_novium_ecosystem_spec(spec_str, args, extra)

    cache = PackageCache()

    name, req, kind = parse_package_spec(spec_str)

    with _tempfile.TemporaryDirectory(prefix="nupm-x-") as td:
        tmp_project = Path(td)
        tmp_manifest = NoviumManifest(name="nupm-x-tmp", version="0.1.0")
        tmp_manifest.save(tmp_project)
        lock_for_entry: Lockfile | None = None

        # Local directory: copy directly into the temp project store and lock it.
        if req and Path(req).is_dir() and not is_url_spec(spec_str):
            src = Path(req)
            # Determine version from package metadata if present.
            version = "*"
            for meta_name in (".novium-package.json", "novium.json"):
                mf = src / meta_name
                if mf.is_file():
                    try:
                        meta = json.loads(mf.read_text(encoding="utf-8"))
                        version = str(meta.get("version", version))
                        break
                    except Exception:
                        pass
            ver_dir = version if version != "*" else "0.0.0"
            store_dir = safe_join(tmp_project, ".novium", "packages", name, ver_dir)
            store_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, store_dir, dirs_exist_ok=True)
            meta_path = store_dir / ".novium-package.json"
            sv = SemVer.parse(version) if version != "*" else SemVer(0, 0, 0)
            meta_path.write_text(
                json.dumps({
                    "name": name, "version": version,
                    "kind": kind, "source": str(src), "checksum": "",
                    "options": {"source": str(src)},
                }, indent=2) + "\n",
                encoding="utf-8",
            )
            lock = Lockfile()
            lock.packages[f"{kind}:{name}"] = LockEntry(
                name=name, version=sv, kind=kind,
                source=str(src), checksum="",
                dependencies={}, options={"source": str(src)})
            lock.save(tmp_project)
            lock_for_entry = lock
            handler = get_handler(kind)
            with contextlib.suppress(Exception):
                handler.post_install(tmp_project, [
                    ResolvedNode(name=name, version=sv,
                                 kind=kind, source=str(src), checksum="",
                                 dependencies={}, options={"source": str(src)})])
        else:
            # Registry / URL spec: install normally into the temp project.
            _apply_dependency(tmp_manifest, name, req, kind)
            rc = execute_install(
                tmp_project, registry_url=getattr(args, "registry", "") or "",
                package_spec=spec_str, allow_source=True, jobs=8,
                dry_run=False, json_out=False, frozen=False, offline=False,
            )
            if rc != 0:
                return rc
            lock_for_entry = Lockfile.load(tmp_project)

        entry = None
        if lock_for_entry:
            entry = lock_for_entry.packages.get(f"{kind}:{name}") or next(
                (e for k, e in lock_for_entry.packages.items()
                 if k.split(":", 1)[-1] == name), None)
        if entry is None:
            print(f"nupm x: package '{name}' not found after install.", file=sys.stderr)
            return 1

        pkg_dir = cache.package_path(entry.name, entry.version, entry.kind)
        if not pkg_dir.is_dir():
            pkg_dir = local_store_dir(tmp_project, entry.kind, entry.name,
                                      str(entry.version))

        # Find an executable entrypoint (.mjs/.js run via node, .py via python).
        entrypoint = None
        for cand in ("run", "start", "main", "app.py", "main.py", "cli.py",
                     "server.py", entry.name,
                     f"{entry.name}.exe", f"{entry.name}.cmd", f"{entry.name}.ps1",
                     f"{entry.name}.mjs", f"{entry.name}.js",
                     "index.nom", "main.nom", "index.nom", "main.nom"):
            p = pkg_dir / cand
            if p.is_file():
                entrypoint = p
                break
        if entrypoint is None:
            for f in sorted(pkg_dir.iterdir()):
                if not f.is_file() or f.name == ".novium-package.json":
                    continue
                if f.suffix.lower() in (".py", ".mjs", ".js") \
                        or _os.access(f, _os.X_OK):
                    entrypoint = f
                    break
        if entrypoint is None:
            print(f"nupm x: no executable entrypoint found in {pkg_dir}",
                  file=sys.stderr)
            return 1

        env = _os.environ.copy()
        env["PATH"] = str(pkg_dir / "bin") + _os.pathsep + env.get("PATH", "")
        suffix = entrypoint.suffix.lower()
        if suffix == ".py":
            cmd = ["python", str(entrypoint), *extra]
        elif suffix in (".mjs", ".js"):
            cmd = ["node", str(entrypoint), *extra]
        else:
            cmd = [str(entrypoint), *extra]
        try:
            result = _subprocess.run(cmd, env=env, cwd=pkg_dir)
        except FileNotFoundError as exc:
            print(f"nupm x: could not execute {entrypoint}: {exc}", file=sys.stderr)
            return 127
        return result.returncode


def cmd_update(args: argparse.Namespace) -> int:
    p_dir = Path.cwd()
    m = NoviumManifest.load(p_dir)
    dry = bool(getattr(args, "dry_run", False))
    background = bool(getattr(args, "background", False))
    if not (dry and getattr(args, "json", False)):
        print(f"Updating dependencies for {m.name}...")
    pkg = getattr(args, "package", None)
    bump = getattr(args, "bump", "minor")
    all_members = bool(getattr(args, "all", False))

    if background:
        # Queue the update as a background job and return immediately.
        from .jobs import create_job
        job_id = create_job("update", {
            "project_dir": str(p_dir),
            "registry_url": args.registry or "",
            "package": pkg,
            "bump": bump,
            "dry_run": dry,
            "json_out": args.json,
        })
        print(f"Background job queued: {job_id}")
        print(f"  Run `nupm job status {job_id}` to check progress.")
        return 0

    if all_members:
        from .workspace import WorkspaceManager
        ws = WorkspaceManager(p_dir)
        any_fail = False
        for mem in sorted(ws.members.values(), key=lambda m: m.key):
            if not mem.path.is_dir():
                continue
            print(f"\n=== Updating {mem.key} ===")
            rc = _update_one(mem.path, args.registry or "", pkg, bump,
                             dry, args.json)
            if rc != 0:
                any_fail = True
        return 1 if any_fail else 0

    if pkg:
        up_flags = _install_flags(args)
        up_flags.pop("from_file", None)
        rc = execute_install(p_dir, registry_url=args.registry or "",
                             package_spec=pkg, **up_flags)
        if rc == 0 and not dry:
            try:
                from .smart import stamp_lockfile
                stamp_lockfile(p_dir)
            except Exception:
                pass
        return rc

    # No package specified: auto-check for newer versions and bump them.
    from .install import check_for_updates
    flags = _install_flags(args)
    flags.pop("from_file", None)
    lock = Lockfile.load(p_dir)
    if lock is None or not lock.packages:
        # Nothing to update yet — just install (creates the lockfile).
        rc = execute_install(p_dir, registry_url=args.registry or "",
                             **flags)
        if rc == 0 and not dry:
            try:
                from .smart import stamp_lockfile
                stamp_lockfile(p_dir)
            except Exception:
                pass
        return rc
    return check_for_updates(
        p_dir, registry_url=args.registry or "",
        allow_source=flags["allow_source"], jobs=flags["jobs"],
        require_signature=flags["require_signature"],
        publisher_key=flags["publisher_key"],
        bump=bump, dry_run=dry, json_out=args.json,
    )


def _update_one(project_dir: Path, registry_url: str, pkg: str | None,
                bump: str, dry: bool, json_out: bool) -> int:
    """Update one project directory; used by --all workspace mode."""
    m = NoviumManifest.load(project_dir)
    print(f"\n=== {m.name} ===")
    if pkg:
        rc = execute_install(project_dir, registry_url=registry_url,
                             package_spec=pkg, **_install_flags_simple())
        return rc
    from .install import check_for_updates
    lock = Lockfile.load(project_dir)
    if lock is None or not lock.packages:
        rc = execute_install(project_dir, registry_url=registry_url,
                             **_install_flags_simple())
        return rc
    return check_for_updates(
        project_dir, registry_url=registry_url, bump=bump,
        dry_run=dry, json_out=json_out,
    )


def _install_flags_simple() -> dict[str, Any]:
    return {
        "allow_source": True,
        "jobs": 8,
        "dry_run": False,
        "json_out": False,
        "frozen": False,
        "offline": False,
        "require_signature": False,
        "publisher_key": "",
        "editable": False,
    }


def _resolve_workspace_member(software: str) -> Path | None:
    """Resolve a workspace member to its project directory.

    Accepts the member key (``test-framework``), the folder name
    (``Novium Test framework``) or a path, and matches case/space/underscore
    insensitively. Returns ``None`` when nothing matches.
    """
    from .workspace import WorkspaceManager

    ws = WorkspaceManager()

    def _norm(value: str) -> str:
        return value.strip().lower().replace("_", "-").replace(" ", "-")

    target = _norm(software)
    for mem in ws.members.values():
        if target in (mem.key.lower(), _norm(mem.path.name)):
            return mem.path
    # Path match: relative to cwd or absolute.
    candidate = Path(software)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    try:
        candidate = candidate.resolve()
    except OSError:
        return None
    for mem in ws.members.values():
        try:
            if mem.path.resolve() == candidate:
                return mem.path
        except OSError:
            continue
    return None


def cmd_plugin(args: argparse.Namespace) -> int:
    """List, enable, disable and inspect third-party plugins."""
    import json as _json

    from .plugins import (
        disable_plugin,
        discover_plugins,
        enable_plugin,
        format_plugin_list,
        load_settings,
    )

    plugins = discover_plugins()
    settings = load_settings()
    action = args.action
    target = getattr(args, "target", "")

    if action in ("enable", "disable"):
        if not target:
            print(f"nupm plugin {action}: a plugin name is required", file=sys.stderr)
            return 2
        if target not in plugins:
            print(f"nupm plugin: unknown plugin '{target}'", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would {action} plugin {target}")
            return 0
        if action == "enable":
            enable_plugin(target)
            print(f"nupm: enabled plugin {target}")
        else:
            disable_plugin(target)
            print(f"nupm: disabled plugin {target}")
        return 0

    if action == "info":
        info = plugins.get(target or "")
        if info is None:
            print(f"nupm plugin: unknown plugin '{target or ''}'", file=sys.stderr)
            return 2
        if getattr(args, "json", False):
            print(_json.dumps(info.__dict__, indent=2, sort_keys=True))
        else:
            print(f"{info.name}  ({info.source})")
            print(f"  location: {info.location}")
            print(f"  module:   {info.module_name}")
            print(f"  about:    {info.description}")
        return 0

    if getattr(args, "json", False):
        print(_json.dumps({
            "plugins": {name: info.__dict__ for name, info in plugins.items()},
            "settings": settings,
        }, indent=2, sort_keys=True))
    else:
        print(format_plugin_list(plugins, settings))
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    """Scaffold a project from a built-in template."""
    import json as _json

    from .templates import TemplateError, create_project, describe_template, list_templates

    template = args.template
    if template == "list":
        for name in list_templates():
            print(f"{name:12} {describe_template(name)}")
        return 0
    if not args.name:
        print("nupm new: a project name is required "
              "(usage: nupm new <template> <name>, e.g. `nupm new lang myproj`). "
              "`nupm new list` shows templates.", file=sys.stderr)
        return 2
    parent = Path(getattr(args, "path", ".")).resolve()
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would scaffold '{args.name}' from template "
              f"'{template}' in {parent / args.name}")
        return 0
    try:
        written = create_project(template, args.name, parent / args.name,
                                 force=bool(getattr(args, "force", False)))
    except TemplateError as exc:
        print(f"nupm new: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"nupm new: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(_json.dumps({"template": template, "name": args.name,
                           "files": [str(p) for p in written]}, indent=2))
    else:
        print(f"nupm: created {template} project '{args.name}' "
              f"({len(written)} files) in {parent / args.name}")
    return 0


def cmd_task(args: argparse.Namespace) -> int:
    """Inspect and manage the per-project task trust store."""
    import json as _json

    from . import ux
    from .tasktrust import (
        allow_command,
        clear_trust,
        deny_command,
        list_trusted,
        load_trust,
        policy_for,
        trust_file,
    )

    project = Path(getattr(args, "path", ".")).resolve()
    action = args.action
    tokens = [str(t) for t in (getattr(args, "command", None) or [])]
    while tokens and tokens[0] == "--":
        tokens.pop(0)
    command = " ".join(tokens).strip()

    if action in ("allow", "deny") and not command:
        print(f"nupm task {action}: a command is required", file=sys.stderr)
        return 2
    if action in ("allow", "deny", "clear") and bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would {action} task trust for "
              f"{command or '(all)'} in {project}")
        return 0
    if action == "allow":
        allow_command(project, command)
        print("nupm: task allowed and remembered")
        return 0
    if action == "deny":
        deny_command(project, command)
        print("nupm: task denied and remembered")
        return 0
    if action == "clear":
        clear_trust(project)
        print(f"nupm: cleared task trust in {trust_file(project)}")
        return 0

    data = load_trust(project)
    policy = policy_for(project)
    allowed = list_trusted(project)
    if action == "trust":
        print(f"Task policy: {policy}")
        print(f"Trust file:  {trust_file(project)}")
        print(f"Allowed: {len(allowed)}, denied: {len(data.get('deny', []))}")
        ux.hint("nupm task allow <command>")
        return 0
    if getattr(args, "json", False):
        print(_json.dumps({"policy": policy, "trust": data}, indent=2, sort_keys=True))
        return 0
    for entry in allowed:
        print(f"allow: {entry.get('command', '')}")
    for entry in data.get("deny", []):
        print(f"deny:  {entry.get('command', '')}")
    return 0


def cmd_share(args: argparse.Namespace) -> int:
    """Serve, list, pull and push files on the local network."""
    from . import share, ux

    token = args.token or os.environ.get("NOVIUM_SHARE_TOKEN", "")
    action = args.action

    if action == "serve":
        root = Path(args.dir or ".").resolve()
        if not root.is_dir():
            print(f"nupm share: directory not found: {root}", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would serve {root} on http://{args.host}:{args.port}")
            return 0
        print(f"nupm share: serving {root} on "
              f"http://{args.host}:{args.port} "
              f"(uploads: {'on' if args.allow_upload else 'off'})")
        try:
            share.start_server(root, host=args.host, port=args.port, token=token,
                               allow_upload=bool(args.allow_upload),
                               upnp=bool(getattr(args, "upnp", False)))
        except KeyboardInterrupt:
            print("\nnupm share: stopped")
        return 0

    if not args.peer:
        print(f"nupm share {action}: a peer host[:port] is required", file=sys.stderr)
        return 2

    if bool(getattr(args, "dry_run", False)):
        if action == "pull":
            directory = Path(args.out or ".").resolve()
            print(f"[dry-run] would pull {args.name or '<file>'} from "
                  f"{args.peer} into {directory}")
        elif action == "push":
            print(f"[dry-run] would push {args.name or '<file>'} to {args.peer}")
        else:
            print(f"[dry-run] would list files on {args.peer}")
        return 0

    if action == "list":
        files = share.list_files(args.peer, token=token)
        if args.json:
            print(json.dumps(files, indent=2, sort_keys=True))
            return 0
        if not files:
            print("No files shared by peer.")
            return 0
        print(f"Files on {args.peer}:")
        for item in files:
            size = ux.human_bytes(int(item.get("size", 0)))
            print(f"  {item.get('name', '')}  ({size})")
        ux.hint(f"nupm share pull {args.peer} <name>")
        return 0

    if not args.name:
        print(f"nupm share {action}: a file name/path is required", file=sys.stderr)
        return 2

    if action == "pull":
        name = args.name
        directory = Path(args.out or ".").resolve()
        destination = directory / Path(name).name
        try:
            path = share.pull_file(args.peer, name, destination, token=token,
                                   expected_sha256=args.sha256)
        except Exception as exc:
            print(f"nupm share pull: {exc}", file=sys.stderr)
            return 1
        print(f"pulled {name} -> {path}")
        return 0

    # push
    source = Path(args.name).resolve()
    if not source.is_file():
        print(f"nupm share push: file not found: {source}", file=sys.stderr)
        return 2
    try:
        share.push_file(args.peer, source, token=token)
    except Exception as exc:
        print(f"nupm share push: {exc}", file=sys.stderr)
        return 1
    print(f"pushed {source.name} -> {args.peer}")
    return 0


def cmd_shell(args: argparse.Namespace) -> int:
    """Generate or install a shell init that controls Novium shims and env vars."""
    from .shell import default_profile, install, render, resolve_root

    if args.action == "prompt":
        from .runtime import get_active_runtime
        from .shell import render_prompt
        from .smart import _load_manifest_dict, needs_sync
        from .software import recommend

        project = Path(getattr(args, "path", ".")).resolve()
        manifest = _load_manifest_dict(project)
        active = get_active_runtime()
        stale, _reason = needs_sync(project)
        recs = recommend(project, save=False)
        theme = (getattr(args, "theme", "") or os.environ.get("NOVIUM_PROMPT_THEME", "plain"))
        try:
            print(render_prompt(
                str(manifest.get("name", project.name)),
                f"{active.name}@{active.version}" if active else "none",
                "stale" if stale else "ok",
                f"{len(recs['missing'])} missing" if recs["missing"] else "ok",
                theme, use_color=not getattr(args, "no_color", False),
            ))
        except ValueError as exc:
            print(f"nupm shell: {exc}", file=sys.stderr)
            return 2
        return 0

    shell = args.shell
    if not shell:
        print("nupm shell: a shell name is required for `init`", file=sys.stderr)
        return 2
    if args.action != "init":
        print(f"nupm shell: unknown action '{args.action}'", file=sys.stderr)
        return 2
    try:
        root = resolve_root(args.root)
        snippet = render(shell, envs=args.env, root=root, python=args.python)
    except ValueError as exc:
        print(f"nupm shell: {exc}", file=sys.stderr)
        return 2

    if not args.install:
        print(snippet, end="")
        return 0

    target = Path(args.profile) if args.profile else default_profile(shell)
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would install {shell} init into {target}")
        return 0
    from .filelog import snapshot

    snapshot(target, command="shell.init")
    path = install(snippet, target)
    print(f"nupm: installed {shell} init in {path}")
    print(f"nupm: restart the shell (or dot-source {path}) to apply it")
    return 0


def cmd_help(args: argparse.Namespace) -> int:
    """Print the command reference.

    ``nupm help`` (no topic) shows the everyday core plus the fun family.
    ``nupm help all`` shows every command (power users).
    """
    import json as _json

    from .cli import build_parser

    json_out = bool(getattr(args, "json", False))
    advanced = bool(getattr(args, "advanced", False))
    topic = getattr(args, "topic", None)
    if json_out and (topic == "all" or advanced):
        # Machine-readable full command list, derived from the live parser
        # so it can never drift from what is actually wired in.
        parser = build_parser(show_all=True)
        commands: list[dict] = []
        seen: dict[int, dict] = {}
        for action in parser._actions:
            if not isinstance(action, argparse._SubParsersAction):
                continue
            for name, sub in action.choices.items():
                desc = (getattr(sub, "description", "")
                        or getattr(sub, "help", "") or "").strip()
                desc = desc.splitlines()[0] if desc else ""
                entry = seen.get(id(sub))
                if entry is None:
                    entry = {"name": name, "aliases": [], "desc": desc}
                    seen[id(sub)] = entry
                    commands.append(entry)
                else:
                    entry["aliases"].append(name)
        print(_json.dumps({"ok": True, "action": "help", "advanced": True,
                            "commands": commands}))
        return 0
    if topic == "all" or advanced:
        build_parser(show_all=True).print_help()
        return 0

    if json_out:
        print(_json.dumps({
            "ok": True,
            "action": "help",
            "commands": [
                {"name": "add", "alias": "i", "desc": "Install a package + add it to your project", "example": "nupm add python"},
                {"name": "run", "alias": "r", "desc": "Sync deps, build if needed, then run the project", "example": "nupm run"},
                {"name": "install", "desc": "Install everything declared in novium.json", "example": "nupm install"},
                {"name": "doctor", "desc": "Scan machine, fix PATH/toolchain/registry issues", "example": "nupm doctor --fix"},
                {"name": "remove", "desc": "Remove a package and re-sync", "example": "nupm remove python"},
                {"name": "fun", "desc": "Fun family: joke, bored, fortune, dadjoke, timers", "example": "nupm fun joke"},
                {"name": "joke", "alias": "fun joke", "desc": "Distinct jokes, never repeating", "example": "nupm joke 3"},
                {"name": "bored", "alias": "fun bored", "desc": "Random offline micro-quest", "example": "nupm bored"},
                {"name": "quests", "desc": "Daily quests, streak, EXP levels and achievements", "example": "nupm quests"},
                {"name": "next", "desc": "Print the best next command for this project", "example": "nupm next"},
                {"name": "holiday", "desc": "This week's holiday special (week-only unlock)", "example": "nupm holiday"},
                {"name": "help", "desc": "Show this menu", "example": "nupm help"},
            ],
            "global_flags": ["--yes", "--json", "--quiet", "--verbose", "--advanced"],
            "note": "Use `nupm help all` or `nupm --advanced` to see every command.",
        }))
        return 0

    from . import theme

    print(theme.header("Novium Package Manager - everyday commands"))
    print()
    print("  add <pkg>       Install a package + add it to your project")
    print("  run             Sync deps, build if needed, then run the project")
    print("  install         Install everything declared in novium.json")
    print("  doctor --fix    Scan machine, fix PATH/toolchain/registry issues")
    print("  remove <pkg>    Remove a package and re-sync")
    print("  help            Show this menu")
    print()
    print("  fun family (jokes, boredom relief, holidays):")
    print("  fun [action]    joke, bored, fortune, dadjoke, timers... (`nupm fun` lists all)")
    print("  joke [count]    Distinct jokes, never repeating (alias: nupm fun joke)")
    print("  bored           Random offline micro-quest (alias: nupm fun bored)")
    print("  quests          Daily quests, streak, EXP levels and achievements")
    print("  next            Print the best next command for this project")
    print("  holiday         This week's holiday special (week-only unlock)")
    print()
    print("Global flags: --yes --json --quiet --verbose --advanced")
    print()
    print("Use `nupm help all` or `nupm --advanced` to see every command.")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    """Git-like history: what NUPM changed, per file or globally."""
    from . import filelog
    from .ux import human_bytes

    path_arg = (getattr(args, "path", "") or "").strip()
    json_out = bool(getattr(args, "json", False))
    limit = int(getattr(args, "limit", 0) or 0) or (
        filelog.DEFAULT_TAIL if not path_arg else 10_000)
    entries = (filelog.entries_for(Path(path_arg).resolve()) if path_arg
               else filelog.recent(limit))
    if json_out:
        print(json.dumps({"entries": entries, "count": len(entries)},
                         indent=2, sort_keys=True))
        return 0
    if not entries:
        if path_arg:
            print(f"No history for {path_arg}.")
        else:
            print("No history yet. NUPM records file changes as they happen "
                  "(see `nupm restore`).")
        return 0
    title = f"History for {path_arg}" if path_arg else "Recent NUPM file changes"
    print(f"{title} (newest first):")
    for e in entries[:limit]:
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"]))
        state = "DELETED" if e.get("deleted") else human_bytes(
            int(e.get("bytes") or 0))
        print(f"  {when}  {state:>10}  {e.get('command') or '-':18} "
              f"{e['path']}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Restore a file from its NUPM history (undo for every tracked write)."""
    from . import filelog
    from .ux import human_bytes

    path_arg = getattr(args, "file", "")
    if not path_arg:
        print("nupm restore: a file path is required.", file=sys.stderr)
        return 2
    # Snapshots are keyed by absolute path; resolve cwd-relative names so
    # `nupm restore novium.json` works from inside the project.
    target = Path(path_arg).resolve()
    offset = int(getattr(args, "to", 0) or 0)
    if getattr(args, "json", False):
        result = filelog.restore(target, offset=offset,
                                 command="restore")
        print(json.dumps({"file": str(target), **result},
                         indent=2, sort_keys=True))
        return 0 if result.get("restored") else 1
    history = filelog.entries_for(target)
    if not history:
        print(f"No history for {target}.", file=sys.stderr)
        return 1
    if offset >= len(history):
        print(f"nupm restore: only {len(history)} snapshot(s) available.",
              file=sys.stderr)
        return 1
    result = filelog.restore(target, offset=offset, command="restore")
    if not result.get("restored"):
        print(f"nupm restore: {result.get('error')}", file=sys.stderr)
        return 1
    if result.get("deleted"):
        print(f"Restored {target} to its state before "
              f"'{result.get('command') or 'unknown'}' "
              f"(file was absent then — removed current copy).")
    else:
        print(f"Restored {target} "
              f"({human_bytes(int(result.get('bytes') or 0))}, from "
              f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(result['from_ts']))}).")
    print("Undo this restore with: nupm restore "
          f"{target}   (the pre-restore state was recorded).")
    return 0


def cmd_error_code(args: argparse.Namespace) -> int:
    """Explain an error-catalog code (``X-XX``) without leaving the terminal."""
    from . import errors

    code = (getattr(args, "code", "") or "").strip()
    json_out = bool(getattr(args, "json", False))
    listing = bool(getattr(args, "list", False)) or not code

    if json_out:
        if listing:
            print(json.dumps(
                [errors.describe(c) for c in sorted(errors.ERRORS)],
                indent=2, sort_keys=True))
            return 0
        print(json.dumps(errors.describe(code), indent=2, sort_keys=True))
        return 0
    if listing:
        print("NUPM error codes (X-XX) — details: docs/error_codes.md")
        for c in sorted(errors.ERRORS):
            print(f"  {c}  {errors.ERRORS[c][0]}")
        return 0
    if not errors.is_valid(code):
        from . import ux

        ux.error(f"unknown error code: {code}", code=code)
        return 1
    print(errors.format_error(code))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """One-glance project + machine health dashboard (offline, read-only)."""
    from . import daemon
    from .smart import needs_sync

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    json_out = bool(getattr(args, "json", False))

    manifest: dict[str, Any] = {}
    manifest_error = ""
    try:
        m = NoviumManifest.load(p_dir)
        manifest = {"name": m.name, "version": str(m.version),
                    "kind": m.kind,
                    "dependencies": len(m.all_dependencies())}
    except Exception as exc:
        manifest_error = str(exc)

    sync_stale, sync_reason = needs_sync(p_dir)
    lock = Lockfile.load(p_dir)
    lock_info = ({"packages": len(lock.packages), "version": lock.version}
                 if lock else {"packages": 0, "version": None})

    cache = PackageCache()

    cache_info: dict[str, Any] = {
        "root": str(cache.root),
        "total_bytes": _dir_size(cache.root),
    }
    daemon_info = daemon.status()
    payload: dict[str, Any] = {
        "project_dir": str(p_dir),
        "manifest": manifest or None,
        "manifest_error": manifest_error or None,
        "sync": {"ok": not sync_stale, "reason": sync_reason},
        "lockfile": lock_info,
        "cache": cache_info,
        "daemon": {"running": bool(daemon_info.get("running")),
                   "port": daemon_info.get("port")},
    }
    if json_out:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    name = (manifest or {}).get("name") or p_dir.name
    print(f"Project: {name} ({p_dir})")
    if manifest:
        print(f"  manifest:   {manifest['name']}@{manifest['version']} "
              f"[{manifest['kind']}] ({manifest['dependencies']} deps)")
    else:
        print(f"  manifest:   INVALID ({manifest_error})  [code 1-02]")
    if sync_stale:
        print(f"  sync:       DRIFT ({sync_reason})  [code 1-05]")
    else:
        print("  sync:       up to date")
    print(f"  lockfile:   {lock_info['packages']} package(s), "
          f"schema v{lock_info['version']}")
    from .ux import human_bytes

    print(f"  cache:      {human_bytes(int(cache_info['total_bytes']))} "
          f"({cache_info['root']})")
    if daemon_info.get("running"):
        print(f"  daemon:     running on port {daemon_info.get('port')}")
    else:
        print("  daemon:     stopped  [code 1-15]")
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    """Explain current policy, recent audit history and tool recommendations."""
    import json as _json
    from dataclasses import asdict

    from . import ux
    from .guard import audit_path, load_policy, verify_audit
    from .software import recommend

    project = Path(getattr(args, "path", ".")).resolve()
    command_tokens = [str(t) for t in (getattr(args, "command", None) or [])]
    json_out = bool(getattr(args, "json", False))
    cleaned: list[str] = []
    index = 0
    while index < len(command_tokens):
        token = command_tokens[index]
        if token == "--json":
            json_out = True
        elif token == "--path" and index + 1 < len(command_tokens):
            project = Path(command_tokens[index + 1]).resolve()
            index += 1
        elif token == "--":
            cleaned.extend(command_tokens[index + 1:])
            break
        else:
            cleaned.append(token)
        index += 1

    ok, detail = verify_audit()
    policy = asdict(load_policy())
    recs = recommend(project, save=False)
    data: dict[str, Any] = {
        "audit": {"ok": ok, "detail": detail, "path": str(audit_path())},
        "policy": policy,
        "recommendations": recs,
    }
    if cleaned:
        from .lockfile import Lockfile
        from .smart import _load_manifest_dict, needs_sync

        command = cleaned[0]
        events: list[dict[str, Any]] = []
        try:
            lines = [ln for ln in audit_path().read_text(encoding="utf-8").splitlines()
                     if ln.strip()]
            for line in lines[-200:]:
                entry = json.loads(line)
                if command in str(entry.get("event", "")):
                    events.append(entry)
        except Exception:
            pass
        manifest = _load_manifest_dict(project)
        lock = Lockfile.load(project)
        stale, reason = needs_sync(project)
        data["command"] = {
            "command": command,
            "events": events[-5:],
            "manifest": bool(manifest),
            "locked_packages": len(lock.packages) if lock else 0,
            "deps_stale": stale,
            "deps_reason": reason,
        }
    if json_out or ux.flag("json"):
        print(_json.dumps(data, indent=2, sort_keys=True))
        return 0
    print(f"Security policy: {', '.join(f'{k}={v}' for k, v in sorted(policy.items()))}")
    print(f"Audit log: {audit_path()} ({detail})")
    if "command" in data:
        info = data["command"]
        print(f"\nCommand: {info['command']}")
        print(f"  manifest: {info['manifest']}, locked packages: {info['locked_packages']}")
        print(f"  dependencies: {info['deps_reason']}")
        if info["events"]:
            print("  recent audit events:")
            for event in info["events"]:
                print(f"    - {event.get('event')} {event.get('data', {})}")
        else:
            print("  recent audit events: (none for this command)")
        ux.hint(f"nupm doctor --fix   (then re-run: nupm {info['command']})")
    detected = ", ".join(sorted(recs["detected"])) or "(none)"
    print(f"Detected tools: {detected}")
    for item in recs["missing"]:
        print(f"Needs attention: {item['name']} - {item['reason']}")
        ux.hint(item["hint"])
    if not recs["missing"]:
        print("No missing tools detected.")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    """Control the persistent NUPM server used by the native fast client."""
    from . import daemon, theme

    action = (getattr(args, "action", "") or "status").lower()
    if action == "status":
        info = daemon.status()
        print(theme.status("ok" if info["running"] else "warn",
                           "nupm daemon", "running" if info["running"] else "stopped"))
        return 0
    if action == "stop":
        ok = daemon.stop()
        print(theme.status("ok" if ok else "warn", "nupm daemon",
                           "stop requested" if ok else "not running"))
        return 0 if ok else 1
    if action == "start":
        info = daemon.status()
        if info["running"]:
            print(theme.status("ok", "nupm daemon", "already running"))
            return 0
        if bool(getattr(args, "dry_run", False)):
            print("[dry-run] would start the nupm daemon in the background")
            return 0
        daemon.spawn_detached(daemon.spawn_argv())
        # Poll briefly so `daemon start` only reports success once the
        # server is actually listening. The shell snippet only calls this
        # when no state file exists, so in steady state this never runs.
        for _ in range(50):
            if daemon.status().get("running"):
                print(theme.status("ok", "nupm daemon", "started (background)"))
                return 0
            time.sleep(0.1)
        print(theme.status("error", "nupm daemon", "failed to start"), file=sys.stderr)
        return 1
    print(f"nupm daemon: unknown action '{action}'", file=sys.stderr)
    return 2


def cmd_fun(args: argparse.Namespace) -> int:
    """Boredom relief: easter eggs, playful jabs and tiny toys."""
    import json as _json

    from . import fun, theme, ux

    action = (getattr(args, "action", "") or "list").strip().lower()
    if action not in fun.ACTIONS:
        ux.warn(f"unknown fun action '{action}'")
        ux.hint("nupm fun list")
        return 2
    value = (getattr(args, "value", "") or "").strip()
    target = (getattr(args, "target", "") or value).strip()
    json_out = bool(getattr(args, "json", False))

    if action == "list":
        text = fun.list_actions()
        if json_out:
            print(_json.dumps({"actions": list(fun.ACTIONS)}, indent=2, sort_keys=True))
        else:
            print(theme.header("nupm fun"))
            print(text)
        return 0

    if action in ("timer", "pomodoro", "countdown"):
        if action == "timer":
            seconds = int(getattr(args, "seconds", 0) or (value or 10))
            rc = fun.timer(seconds)
        elif action == "pomodoro":
            minutes = int(getattr(args, "minutes", 0) or (value or 25))
            rc = fun.pomodoro(minutes)
        else:
            seconds = int(getattr(args, "seconds", 0) or (value or 5))
            rc = fun.countdown(seconds)
        if json_out:
            print(_json.dumps({"action": action, "ok": rc == 0}))
        return rc

    results = {
        "fortune": fun.fortune,
        "fact": fun.fact,
        "quote": fun.quote,
        "dadjoke": fun.dadjoke,
        "magic8ball": lambda: fun.eight_ball(value),
        "coinflip": fun.coinflip,
        "ascii": lambda: fun.ascii_art(value or "logo"),
        "roast": lambda: fun.roast(target),
        "blame": lambda: fun.blame(target),
        "excuse": fun.excuse,
        "clock": fun.clock,
        "joke": lambda: fun.joke(value),
        "bored": fun.bored,
    }
    text = results[action]()
    if json_out:
        print(_json.dumps({"action": action, "result": text}, indent=2))
        return 0
    if action == "ascii":
        print(text)
    else:
        import textwrap

        lines: list[str] = []
        for raw in text.strip().splitlines():
            lines.extend(textwrap.wrap(raw, width=66) or [""])
        print(theme.panel(f"nupm fun - {action}", lines, width=72))
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    """Measure CLI speed, command latency and install/verify ETA."""
    import json as _json

    from . import benchmark, theme, ux

    runs = max(1, int(getattr(args, "runs", 3) or 3))
    size_mb = max(1, int(getattr(args, "size", 150) or 150))
    with theme.Spinner("Benchmarking this machine"):
        data = benchmark.measure(runs=runs, size_mb=size_mb)
    if getattr(args, "json", False):
        print(_json.dumps(data, indent=2, sort_keys=True))
        return 0
    if theme.enabled() and not ux.flag("quiet"):
        print(theme.header("Performance"))
    print(benchmark.format_report(data))
    ux.note(theme.tip("Lower latency = faster commands; ETA assumes local-disk verify speed."))
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    """Fresh-PC onboarding: scan dependencies, install with approval, register."""
    import json as _json

    from . import __version__ as _version
    from . import onboard, theme, ux

    scope = "global" if getattr(args, "global_scope", False) else "user"
    only_raw = (getattr(args, "only", "") or "").strip()
    only = [part.strip() for part in only_raw.split(",") if part.strip()] or None
    shell_raw = (getattr(args, "shell", "") or "").strip()
    shells = [part.strip() for part in shell_raw.split(",") if part.strip()] or None
    yes = bool(getattr(args, "setup_yes", False) or getattr(args, "global_yes", False))
    simulate_fresh = bool(getattr(args, "simulate_fresh", False))
    dry_run = bool(getattr(args, "dry_run", False)) or simulate_fresh
    json_out = bool(getattr(args, "json", False))
    include_optional = bool(getattr(args, "with_optional", False))

    started = time.monotonic()
    joke_index = [0]
    from . import progress

    # A single slow installer step emits no callback; this heartbeat keeps the
    # bar and jokes moving so the window never looks hung.
    heartbeat = progress.LiveProgress(
        "setup", 1,
        enabled=not json_out and not dry_run and not ux.flag("quiet"))

    def show_progress(done: int, total: int) -> None:
        heartbeat.set(done)
        heartbeat.total = max(1, total)
        if json_out or dry_run or ux.flag("quiet"):
            return
        elapsed = max(0.1, time.monotonic() - started)
        sys.stderr.write(progress.render("setup", done, total, elapsed,
                                         joke_index=joke_index[0]))
        sys.stderr.flush()
        joke_index[0] += 1
        if done >= total:
            sys.stderr.write("\n")

    with heartbeat:
        result = onboard.run_setup(
            scope=scope, only=only, include_optional=include_optional,
            yes=yes, dry_run=dry_run, no_register=bool(getattr(args, "no_register", False)),
            shells=shells, simulate_fresh=simulate_fresh, progress=show_progress,
        )
    if json_out:
        print(_json.dumps(result, indent=2, sort_keys=True))
        return 0

    if theme.enabled() and not ux.flag("quiet"):
        print(theme.banner(f"v{_version}", subtitle="Fresh-PC onboarding"))
        print()

    found = result["scan"]
    rows: list[str] = []
    for _key, info in sorted(found.items()):
        version = f" {info['version']}" if info.get("version") else ""
        if info.get("ok"):
            rows.append(theme.status("ok", f"{info['label']}{version}", "ready"))
        elif info.get("installed"):
            rows.append(theme.status("warn", f"{info['label']}{version}", "needs upgrade"))
        else:
            rows.append(theme.status("error", info["label"], "missing"))
    print(theme.panel(f"System scan  ({scope})", rows, width=74), flush=True)

    plan = result["plan"]
    if not plan:
        print("\n" + theme.status("ok", "Everything is present."), flush=True)
    else:
        print("\n" + theme.header(f"Proposed actions  ({len(plan)})"), flush=True)
        for action in plan:
            steps = action["steps"]
            detail = steps[0] if steps else ""
            print(theme.status("info", f"{action['kind']} {action['label']}", detail), flush=True)
    if dry_run:
        if simulate_fresh:
            ux.note(theme.tip("Fresh-PC simulation: nothing was changed."))
        else:
            ux.note(theme.tip("Dry run: nothing was changed."))
        return 0

    applied = result["applied"]
    registry = result["registered"]
    if applied["failed"] or applied["skipped"]:
        print(theme.status("warn", "Install", f"{len(applied['applied'])} applied, "
              f"{len(applied['skipped'])} skipped, {len(applied['failed'])} failed"), flush=True)
    else:
        print(theme.status("ok", "Install", f"{len(applied['applied'])} applied"), flush=True)
    if registry:
        verified = "verified" if registry.get("verified") else "unverified"
        print(theme.status("ok" if registry.get("verified") else "warn",
                           "Registration", f"{registry.get('bin_dir')} ({verified})"), flush=True)
        if registry.get("policy"):
            print(theme.status("info", "PowerShell policy", registry["policy"]), flush=True)
    ux.hint("nupm doctor")
    return 1 if applied["failed"] else 0


def cmd_quickstart(args: argparse.Namespace) -> int:
    """Friendly first-run check: manifest, toolchain and next steps."""
    from . import theme, ux
    from .smart import _load_manifest_dict
    from .software import recommend, scan

    _beta_notice()
    if theme.enabled() and not ux.flag("quiet"):
        print(theme.header("Quickstart"))
    project = Path(getattr(args, "path", ".")).resolve()
    manifest = _load_manifest_dict(project)
    if not manifest:
        print(f"No manifest found in {project}.")
        ux.hint("nupm init my-project")
        return 1
    scan(project)
    recs = recommend(project, save=False)
    print(f"Project: {manifest.get('name', project.name)}")
    print(f"Detected tools: {', '.join(sorted(recs['detected'])) or '(none)'}")
    if recs["missing"]:
        print("Your toolchain could be happier:")
        for item in recs["missing"][:5]:
            print(f"  - {item['name']}: {item['reason']}")
        ux.hint("nupm setup (scan, install with approval and register globally)")
    print("All set. Everyday commands:")
    print("  nupm i <package>   add and install a dependency")
    print("  nupm b             build this project")
    print("  nupm t             run tests")
    print("  nupm doctor        check the project's health")
    return 0


def cmd_software(args: argparse.Namespace) -> int:
    """Show/scan the installed-software ledger and get recommendations."""
    import json as _json

    from .software import global_ledger_path, load_ledger, project_ledger_path, recommend, scan

    project = Path(args.path).resolve()
    action = args.action
    json_out = bool(getattr(args, "json", False))
    data: dict[str, Any]

    if action == "scan":
        ledger = scan(project, save=not bool(getattr(args, "dry_run", False)))
        data = {
            "global_ledger": str(global_ledger_path()),
            "project_ledger": str(project_ledger_path(project)),
            "tools": sorted(ledger.get("tools", {})),
            "projects": sorted(ledger.get("projects", {})),
        }
    elif action == "list":
        ledger = load_ledger(global_ledger_path())
        data = {
            "global_ledger": str(global_ledger_path()),
            "project_ledger": str(project_ledger_path(project)),
            "tools": ledger.get("tools", {}),
            "packages": ledger.get("packages", {}),
            "projects": ledger.get("projects", {}),
        }
    else:
        data = recommend(project, registry_url=getattr(args, "registry", ""))

    if json_out:
        print(_json.dumps(data, indent=2, sort_keys=True))
        return 0

    if action == "recommend":
        print(f"Detected tools: {', '.join(sorted(data['detected'])) or '(none)'}")
        missing = data["missing"]
        if missing:
            print("Missing tools:")
            for item in missing:
                print(f"  - {item['name']}: {item['reason']}")
                print(f"      install: {item['hint']}")
        else:
            print("No missing tools detected.")
        if data["upgrades"]:
            print("Upgrade suggestions:")
            for item in data["upgrades"]:
                current = f" {item.get('current')}" if item.get("current") else ""
                print(f"  - {item['name']}{current}: {item['hint']}")
        return 0

    print(f"Global ledger:  {data['global_ledger']}")
    print(f"Project ledger: {data['project_ledger']}")
    if action == "scan":
        print(f"Detected tools: {', '.join(data['tools']) or '(none)'}")
        print(f"Known projects: {len(data['projects'])}")
    else:
        for name, info in sorted(data["tools"].items()):
            version = info.get("version") or "?"
            print(f"  {name:12} {version:12} {info.get('path', '')}")
        if data["packages"]:
            print("NUPM packages:")
            for name, version in sorted(data["packages"].items()):
                print(f"  {name:24} {version}")
    return 0


def cmd_toolchain(args: argparse.Namespace) -> int:
    """Detect, delegate to and shim external tools used with NUPM/novium."""
    import json as _json

    from .software import TOOLS, detect_tools, exec_tool, materialize_shims, recommend, shim_dir

    action = args.action
    json_out = bool(getattr(args, "json", False))
    tool = getattr(args, "tool", "")
    path_value = args.path
    extras = [str(t) for t in (getattr(args, "extra", None) or [])]
    # argparse.REMAINDER swallows flags placed after the action, so recover the
    # ones we own here and keep everything else as tool arguments.
    cleaned: list[str] = []
    index = 0
    while index < len(extras):
        token = extras[index]
        if token == "--json":
            json_out = True
        elif token in ("--tool", "--path") and index + 1 < len(extras):
            if token == "--tool":
                tool = extras[index + 1]
            else:
                path_value = extras[index + 1]
            index += 1
        elif token == "--":
            cleaned.extend(extras[index + 1:])
            break
        else:
            cleaned.append(token)
        index += 1
    extras = cleaned
    project = Path(path_value).resolve()

    if action in ("detect", "list"):
        # refresh=False honours the 30 s in-process / 6 h disk caches (the
        # disk-cache signature includes resolved paths, so a newly
        # installed tool still shows up immediately).
        tools = detect_tools()
        if json_out:
            print(_json.dumps(tools, indent=2, sort_keys=True))
        else:
            print(f"{'tool':12} {'version':14} kind        path")
            for name, info in sorted(tools.items()):
                print(f"{name:12} {(info.get('version') or '?'):14} "
                      f"{info.get('kind', ''):10}  {info.get('path', '')}")
            known = sorted(set(TOOLS) - set(tools))
            if known:
                print(f"Not found: {', '.join(known)}")
        return 0

    if action == "exec":
        rest = extras[1:] if not tool and extras else extras
        if not tool and extras:
            tool = extras[0]
            rest = extras[1:]
        if not tool:
            print("nupm toolchain: exec needs a tool name (--tool NAME)", file=sys.stderr)
            return 2
        return exec_tool(tool, rest, project)

    if action == "shims":
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would create tool shims in {shim_dir(project)}")
            return 0
        written = materialize_shims(project)
        print(f"nupm: created {len(written)} tool shim(s) in {shim_dir(project)}")
        return 0

    # recommend
    data = recommend(project, registry_url=getattr(args, "registry", ""))
    if json_out:
        print(_json.dumps(data, indent=2, sort_keys=True))
        return 0
    print(f"Detected tools: {', '.join(sorted(data['detected'])) or '(none)'}")
    for item in data["missing"]:
        print(f"  - {item['name']}: {item['reason']} -> {item['hint']}")
    for item in data["upgrades"]:
        print(f"  upgrade {item['name']}: {item['hint']}")
    return 0


def cmd_novium(args: argparse.Namespace) -> int:
    """Delegate ``nupm novium ...`` to the full family umbrella CLI.

    The standalone ``novium`` command is intentionally a pure build/run/test/
    lint front-end. The rest of the family (list, install, runtime, use, ...)
    stays reachable through this subcommand.
    """
    from .family import main as family_main

    extra = list(getattr(args, "extra", []) or [])
    stack = getattr(args, "stack", "")
    if stack:
        extra = ["--stack", stack, *extra]
    if getattr(args, "dry_run", False):
        extra = ["--dry-run", *extra]
    return int(family_main(extra))


def cmd_b(args: argparse.Namespace) -> int:
    from .actions import do_build
    from .selfupdate import maybe_self_update
    project_dir = Path.cwd()
    software = getattr(args, "software", None)
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            print(f"nupm b: unknown software '{software}'", file=sys.stderr)
            return 1
        print(f"nupm b: targeting workspace member '{software}' -> {resolved}")
        project_dir = resolved
    maybe_self_update(getattr(args, "registry", ""))
    return do_build(project_dir, profile=getattr(args, "profile", "release"),
                    registry_url=getattr(args, "registry", "") or "",
                    no_sync=getattr(args, "no_sync", False))


def cmd_r(args: argparse.Namespace) -> int:
    import json as _json

    from .actions import do_run
    from .selfupdate import maybe_self_update
    project_dir = Path.cwd()
    software = getattr(args, "software", None)
    json_out = bool(getattr(args, "json", False))
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            if json_out:
                print(_json.dumps({"ok": False, "action": "run", "error": f"unknown software '{software}'"}))
            else:
                print(f"nupm run: unknown software '{software}'", file=sys.stderr)
            return 1
        print(f"nupm run: targeting workspace member '{software}' -> {resolved}")
        project_dir = resolved
    maybe_self_update(getattr(args, "registry", ""))
    rest = list(getattr(args, "extra", []) or [])
    no_sync = bool(getattr(args, "no_sync", False))
    no_env = bool(getattr(args, "no_env", False))
    # argparse.REMAINDER swallows flags placed after `r`; recover them.
    clean: list[str] = []
    for tok in rest:
        if tok == "--no-sync":
            no_sync = True
        elif tok == "--no-env":
            no_env = True
        elif tok == "--":
            continue
        else:
            clean.append(tok)
    rc = do_run(project_dir, extra_args=clean,
                registry_url=getattr(args, "registry", "") or "",
                no_sync=no_sync, use_env=not no_env)
    if json_out:
        print(_json.dumps({"ok": rc == 0, "action": "run", "rc": rc,
                           "project_dir": str(project_dir)}))
    return rc


def cmd_t(args: argparse.Namespace) -> int:
    """Test the current project/member: prefer a declared test task, else stress."""
    from .smart import _run_shell, declared_task

    software = getattr(args, "software", None)
    project_dir = Path.cwd()
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            print(f"nupm test: unknown software '{software}'", file=sys.stderr)
            return 1
        project_dir = resolved
    declared = declared_task(project_dir, "test")
    if declared:
        if software:
            print(f"nupm test: targeting workspace member '{software}' -> {project_dir}")
        return _run_shell(declared, project_dir)
    args.tier = getattr(args, "tier", "quick")
    args.only = getattr(args, "only", "") or ""
    args.path = str(project_dir)
    args.extra_args = getattr(args, "extra_args", "") or ""
    if software:
        args.software = None  # already resolved into args.path
    return cmd_stress(args)


def cmd_lint(args: argparse.Namespace) -> int:
    """Run the project's declared lint task (``ecosystem.nupm.lint``)."""
    from .smart import _run_shell, declared_task

    project_dir = Path.cwd()
    software = getattr(args, "software", None)
    if software:
        resolved = _resolve_workspace_member(software)
        if resolved is None:
            print(f"nupm lint: unknown software '{software}'", file=sys.stderr)
            return 1
        project_dir = resolved
    declared = declared_task(project_dir, "lint")
    if not declared:
        print(f"nupm lint: no 'ecosystem.nupm.lint' declared in {project_dir}")
        return 0
    return _run_shell(declared, project_dir)


def cmd_self_update(args: argparse.Namespace) -> int:
    from .selfupdate import check_self_update, do_self_update

    if getattr(args, "check", False):
        avail, current, newest = check_self_update(getattr(args, "registry", "") or "")
        if avail:
            print(f"nupm: {current} -> {newest} available")
            return 0
        print(f"nupm: already current ({current})")
        from .errors import format_error

        print(format_error("0-04"))
        return 0
    if bool(getattr(args, "dry_run", False)):
        avail, current, newest = check_self_update(
            getattr(args, "registry", "") or "")
        print(f"[dry-run] would update nupm {current} -> {newest}"
              if avail else f"[dry-run] already current ({current})")
        return 0
    return do_self_update(getattr(args, "registry", "") or "")


def cmd_harden(args: argparse.Namespace) -> int:
    from .harden import harden_project, render_report
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    rep = harden_project(p_dir, registry_url=getattr(args, "registry", "") or "",
                         workspace_audit=not getattr(args, "no_workspace", False))
    print(render_report(rep))
    from . import ux

    if rep.failed:
        print("Needs attention before shipping.")
        ux.hint("nupm fix   (applies safe repairs automatically)")
    elif not ux.flag("quiet"):
        print("All checks look good.")
    return 1 if rep.failed else 0


def cmd_lock(args: argparse.Namespace) -> int:
    """Deterministic lockfile utilities: create, verify integrity, print content hash."""
    p_dir = Path(getattr(args, "path", ".") or ".").resolve()

    if args.action == "create":
        return _cmd_lock_create(args, p_dir)

    lock = Lockfile.load(p_dir)
    if lock is None:
        from .lockfile import LOCKFILE_NAMES

        corrupt = next((p_dir / name for name in LOCKFILE_NAMES
                        if (p_dir / name).is_file()), None)
        if corrupt is None:
            print("No lockfile found. Run `nupm i` or `nupm lock create --registry-url <url>` first.", file=sys.stderr)
            return 1
        from .errors import format_error

        print(f"{corrupt.name} exists but could not be parsed — the lockfile is corrupt.",
              file=sys.stderr)
        print(format_error("1-04", f"{corrupt.name}: not valid JSON"), file=sys.stderr)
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

    if args.action == "explain":
        try:
            manifest = NoviumManifest.load(p_dir)
            direct = {d.name: d.requirement
                      for d in manifest.all_dependencies()}
            project_name = manifest.name
        except Exception:
            direct, project_name = {}, ""
        pulled_by: dict[str, list[str]] = {}
        for key, entry in lock.packages.items():
            requirer = entry.name or key.split(":", 1)[-1]
            for dep in entry.dependencies:
                pulled_by.setdefault(dep, []).append(requirer)
        rows = []
        for key, entry in sorted(lock.packages.items()):
            base = entry.name or key.split(":", 1)[-1]
            rows.append({
                "name": base, "kind": entry.kind,
                "version": str(entry.version),
                "direct": base in direct,
                "requirement": direct.get(base, ""),
                "pulled_by": sorted(set(pulled_by.get(base, []))),
            })
        if getattr(args, "json", False):
            print(json.dumps({
                "project": project_name,
                "lockfile_version": lock.version,
                "content_hash": lock.compute_content_hash(),
                "packages": rows,
            }, indent=2, sort_keys=True))
            return 0
        print(f"Why the lockfile is what it is ({p_dir / 'novium.lock.json'}):")
        print(f"  schema v{lock.version}, {len(rows)} package(s), "
              f"contentHash {lock.compute_content_hash()[:12]}...")
        for r in rows:
            tag = "direct dependency" if r["direct"] else "transitive"
            via = (f" (pulled by {', '.join(r['pulled_by'])})"
                   if r["pulled_by"] else "")
            req = f" (requirement: {r['requirement']})" if r["requirement"] else ""
            print(f"  [{r['kind']}] {r['name']}@{r['version']}  {tag}{req}{via}")
        return 0

    # verify
    problems = lock.verify_checksums() + lock.verify_content_hash()
    if not problems:
        print(f"lock: OK ({len(lock.packages)} package(s), contentHash verified)")
        return 0
    print(f"lock: {len(problems)} problem(s):")
    for p in problems:
        print(f"  - {p}")
    from .errors import format_error

    print(format_error("1-04", f"{len(problems)} problem(s) in novium.lock.json"))
    return 1


def _cmd_lock_create(args: argparse.Namespace, p_dir: Path) -> int:
    """Resolve dependencies from the manifest against a registry and write novium.lock.json."""
    registry_url = getattr(args, "registry_url", None) or os.environ.get("NOVIUM_REGISTRY", "")
    if not registry_url:
        print("nupm lock create: --registry-url is required (or set NOVIUM_REGISTRY).", file=sys.stderr)
        return 1

    # Lazy import to avoid heavy dependencies at CLI startup
    from .manifest import NoviumManifest
    from .registry_resolver import RegistryResolver

    manifest_path = p_dir / "novium.json"
    try:
        manifest = NoviumManifest.load(manifest_path)
    except FileNotFoundError:
        print(f"nupm lock create: {manifest_path} not found. Run `nupm init` first.", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"nupm lock create: invalid manifest: {exc}", file=sys.stderr)
        return 1

    requirements = dict(manifest.dependencies)
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would resolve {len(requirements)} requirement(s) "
              f"from {registry_url} into {p_dir / 'novium.lock.json'}")
        return 0
    if not requirements:
        # Write an empty lockfile
        from .lockfile import Lockfile
        lock = Lockfile()
        lock.save(p_dir / "novium.lock.json")
        print("lock: no dependencies, wrote empty novium.lock.json")
        return 0

    try:
        resolver = RegistryResolver(registry_url=registry_url)
        lockfile = resolver.resolve_and_lock(
            requirements=requirements,
            output_path=p_dir / "novium.lock.json",
        )
        print(f"lock: resolved {len(lockfile.packages)} package(s), wrote novium.lock.json")
        return 0
    except Exception as exc:
        print(f"nupm lock create: resolution failed: {exc}", file=sys.stderr)
        return 1


def _sbom_component_map(path: Path) -> dict[str, str]:
    """Return ``name -> version`` for a project dir, lockfile or SBOM file."""
    from .sbom import build_sbom

    def _from_doc(doc: dict[str, Any]) -> dict[str, str]:
        if doc.get("bomFormat") == "CycloneDX":
            return {str(c.get("name", "")): str(c.get("version", ""))
                    for c in doc.get("components", [])}
        return {str(p.get("name", "")): str(p.get("versionInfo", ""))
                for p in doc.get("packages", [])}

    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if data.get("bomFormat") == "CycloneDX" or data.get("spdxVersion"):
            return _from_doc(data)
        lock = Lockfile.load(path)
        if lock is None:
            raise ValueError(f"{path}: not a lockfile or SBOM document")
        manifest = NoviumManifest(name=path.parent.name, version="0.0.0",
                                  edition="2024", kind="lang")
        return _from_doc(build_sbom(manifest, lock))
    lock = Lockfile.load(path) or Lockfile()
    try:
        manifest = NoviumManifest.load(path)
    except Exception:
        manifest = NoviumManifest(name=path.name, version="0.0.0",
                                  edition="2024", kind="lang")
    return _from_doc(build_sbom(manifest, lock))


def cmd_sbom(args: argparse.Namespace) -> int:
    """Emit a CycloneDX or SPDX SBOM for the project (or workspace) pinned by its lockfile."""
    from . import __version__ as _nupm_version
    from .manifest import ManifestError
    from .sbom import build_sbom, build_spdx, build_workspace

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    fmt = getattr(args, "format", "cyclonedx") or "cyclonedx"
    timestamp = ""
    if getattr(args, "timestamp", False):
        import datetime as _dt
        timestamp = _dt.datetime.now(_dt.timezone.utc).isoformat()
    v = str(_nupm_version)

    diff = getattr(args, "diff", None)
    if diff:
        try:
            before = _sbom_component_map(Path(diff[0]))
            after = _sbom_component_map(Path(diff[1]))
        except ValueError as exc:
            print(f"nupm sbom --diff: {exc}", file=sys.stderr)
            return 1
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
        payload = {
            "before": diff[0], "after": diff[1],
            "added": [{"name": n, "version": after[n]} for n in added],
            "removed": [{"name": n, "version": before[n]} for n in removed],
            "changed": [{"name": n, "from": before[n], "to": after[n]} for n in changed],
        }
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"SBOM diff: {diff[0]} -> {diff[1]}")
            for a in payload["added"]:
                print(f"  [+] {a['name']} {a['version']}")
            for r in payload["removed"]:
                print(f"  [-] {r['name']} {r['version']}")
            for c in payload["changed"]:
                print(f"  [~] {c['name']} {c['from']} -> {c['to']}")
            if not (added or removed or changed):
                print("  (no dependency changes)")
        return 1 if (added or removed or changed) else 0

    if getattr(args, "workspace", False):
        from .workspace import WorkspaceManager

        ws = WorkspaceManager(p_dir)
        items: list[tuple[NoviumManifest, Lockfile]] = []
        for mem in sorted(ws.members.values(), key=lambda m: m.key):
            if mem.manifest is None:
                continue
            items.append((mem.manifest, Lockfile.load(mem.path) or Lockfile()))
        if not items:
            print("nupm sbom: no workspace members with a manifest found", file=sys.stderr)
            return 1
        label = str(ws.config.get("workspace") or ws.config.get("name") or ws.root.name)
        document = build_workspace(items, label, fmt, tool_version=v, timestamp=timestamp)
        count = len(document.get("components") or document.get("packages") or [])
        scope = f"workspace '{label}' ({len(items)} member(s))"
    else:
        try:
            manifest = NoviumManifest.load(p_dir)
        except ManifestError as exc:
            print(f"nupm sbom: {exc}", file=sys.stderr)
            return 1
        lock = Lockfile.load(p_dir)
        if lock is None:
            print("nupm sbom: no lockfile found; emitting root component only "
                  "(run `nupm i` to pin dependencies)", file=sys.stderr)
            lock = Lockfile()
        if fmt == "spdx":
            document = build_spdx(manifest, lock, tool_version=v, timestamp=timestamp)
        else:
            document = build_sbom(manifest, lock, tool_version=v, timestamp=timestamp)
        count = len(document.get("components") or document.get("packages") or [])
        scope = f"{count} component(s)"

    text = json.dumps(document, indent=2, sort_keys=True) + "\n"
    out = (getattr(args, "out", "") or "").strip()
    if out and bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would write {fmt} SBOM ({scope}) to {Path(out)}")
        return 0
    if out:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"wrote {fmt} SBOM ({scope}) to {out_path}")
    else:
        sys.stdout.write(text)
    return 0


def _split_csv(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def _load_license_policy(p_dir: Path) -> dict[str, Any]:
    """Load a versioned license policy from the project.

    Precedence: ``.novium/policy.json`` (``{"licenses": {...}}`` or a bare
    mapping) wins over ``novium.json``'s ``policy.licenses`` (or ``policy``)
    block. Recognised keys: ``allow``, ``deny`` (lists or CSV strings) and
    ``strict`` (bool). Missing/!JSON files are ignored so the command works
    unchanged for projects that only pass CLI flags.
    """
    policy: dict[str, Any] = {"allow": [], "deny": [], "strict": False}

    def _apply(block: Any) -> None:
        if not isinstance(block, dict):
            return
        inner = block.get("licenses")
        src = inner if isinstance(inner, dict) else block
        if "allow" in src and not policy["allow"]:
            policy["allow"] = _split_csv(src.get("allow"))
        if "deny" in src and not policy["deny"]:
            policy["deny"] = _split_csv(src.get("deny"))
        if isinstance(src.get("strict"), bool) and src["strict"]:
            policy["strict"] = True

    standalone = p_dir / ".novium" / "policy.json"
    if standalone.is_file():
        with contextlib.suppress(Exception):
            _apply(json.loads(standalone.read_text(encoding="utf-8")))
    for name in ("novium.json", "nupm.json"):
        f = p_dir / name
        if f.is_file():
            with contextlib.suppress(Exception):
                _apply(json.loads(f.read_text(encoding="utf-8")).get("policy"))
            break
    return policy


def cmd_licenses(args: argparse.Namespace) -> int:
    """Report declared licenses for the project and every locked dependency.

    Enforces an optional policy: ``--deny`` lists licenses that must not appear
    and ``--allow`` restricts to a whitelist (a non-empty allow-list flags both
    unlisted and ``UNKNOWN`` licenses). ``--strict`` additionally fails on any
    undeclared license regardless of policy. A versioned policy in
    ``.novium/policy.json`` or ``novium.json`` (``policy.licenses``) seeds the
    defaults; explicit CLI flags take precedence.
    """
    from .manifest import ManifestError
    from .sbom import evaluate_license_policy, license_report

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    try:
        manifest = NoviumManifest.load(p_dir)
    except ManifestError as exc:
        print(f"nupm licenses: {exc}", file=sys.stderr)
        return 1

    rows = license_report(manifest, Lockfile.load(p_dir))
    unknown = [r for r in rows if r["license"] == "UNKNOWN"]
    file_policy = _load_license_policy(p_dir)
    allow = [a.strip() for a in (getattr(args, "allow", "") or "").split(",") if a.strip()]
    deny = [d.strip() for d in (getattr(args, "deny", "") or "").split(",") if d.strip()]
    strict = bool(getattr(args, "strict", False)) or bool(file_policy["strict"])
    allow = allow or list(file_policy["allow"])
    deny = deny or list(file_policy["deny"])
    violations = evaluate_license_policy(rows, allow=allow, deny=deny)

    if getattr(args, "json", False):
        print(json.dumps({
            "packages": rows,
            "unknown": len(unknown),
            "policy": {"allow": allow, "deny": deny, "strict": strict},
            "violations": violations,
        }, indent=2, sort_keys=True))
    else:
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["license"]] = counts.get(r["license"], 0) + 1
            star = "*" if r["root"] else " "
            print(f"  {star} {r['name']} {r['version']} [{r['kind']}]  {r['license']}")
        summary = ", ".join(f"{lic}: {n}" for lic, n in sorted(counts.items()))
        print(f"\n{len(rows)} component(s) - {summary}")
        if unknown:
            print(f"{len(unknown)} component(s) declare no license.")
        for v in violations:
            print(f"  [POLICY] {v['name']} {v['version']}: {v['reason']}")
        if violations:
            print(f"license policy: {len(violations)} violation(s).")

    if violations or (unknown and strict):
        return 1
    return 0


def cmd_completion(args: argparse.Namespace) -> int:
    """Emit a shell completion script generated from the live CLI parser."""
    from .cli import build_parser
    from .completion import render

    try:
        script = render(args.shell, build_parser())
    except ValueError as exc:
        print(f"nupm completion: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(script)
    return 0


def cmd_ci(args: argparse.Namespace) -> int:
    """One-shot CI gate: sync -> build -> test -> harden -> lock -> audit -> sbom."""
    from .audit import AuditError, load_advisories
    from .audit import scan as _scan
    from .harden import harden_project
    from .sbom import build_sbom

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    registry_url = getattr(args, "registry", "") or ""
    json_out = bool(getattr(args, "json", False))
    offline = bool(getattr(args, "offline", False))
    frozen = bool(getattr(args, "frozen", False))
    skip = {
        "build": bool(getattr(args, "no_build", False)),
        "test": bool(getattr(args, "no_test", False)),
        "sbom": bool(getattr(args, "no_sbom", False)),
        "audit": bool(getattr(args, "no_audit", False)),
        "harden": bool(getattr(args, "no_harden", False)),
    }

    stages: list[dict[str, Any]] = []

    def record(name: str, status: str, detail: str) -> None:
        stages.append({"stage": name, "status": status, "detail": detail})

    # In --json mode the sub-stages must not pollute stdout.
    import contextlib as _contextlib
    import io as _io

    _silence = _contextlib.ExitStack()
    _silence.__enter__()
    if json_out:
        _silence.enter_context(_contextlib.redirect_stdout(_io.StringIO()))
        _silence.enter_context(_contextlib.redirect_stderr(_io.StringIO()))

    # 1. sync (resolve + install + lock; honours --offline/--frozen)
    rc = execute_install(p_dir, registry_url=registry_url,
                         offline=offline, frozen=frozen)
    record("sync", "pass" if rc == 0 else "fail", f"rc={rc}")

    # 2. build
    if skip["build"]:
        record("build", "skip", "--no-build")
    else:
        from .actions import do_build
        brc = do_build(p_dir, registry_url=registry_url, no_sync=True)
        record("build", "pass" if brc == 0 else "fail", f"rc={brc}")

    # 3. test (declared task, else stress framework if present, else skip)
    if skip["test"]:
        record("test", "skip", "--no-test")
    else:
        from .smart import declared_task
        from .workspace import WorkspaceManager
        declared = declared_task(p_dir, "test")
        tf_dir = WorkspaceManager(p_dir).root / "Novium Test framework"
        if declared:
            from .smart import _run_shell
            trc = _run_shell(declared, p_dir)
            record("test", "pass" if trc == 0 else "fail", f"rc={trc} (declared task)")
        elif (tf_dir / "novium_stress").is_dir():
            ns = argparse.Namespace(tier=getattr(args, "tier", "quick"), only="",
                                    path=str(p_dir), changed=False, base="",
                                    reuse="", extra_args="", software=None)
            trc = cmd_stress(ns)
            record("test", "pass" if trc == 0 else "fail", f"rc={trc} (stress)")
        else:
            record("test", "skip", "no declared test task / framework not found")

    # 4. harden
    if skip["harden"]:
        record("harden", "skip", "--no-harden")
    else:
        rep = harden_project(p_dir, registry_url=registry_url,
                             workspace_audit=not getattr(args, "no_workspace", False))
        record("harden", "fail" if rep.failed else "pass",
               f"{len(rep.findings)} finding(s)")

    # 5. lock verify
    lock = Lockfile.load(p_dir)
    if lock is None:
        record("lock", "skip", "no lockfile")
    else:
        problems = lock.verify_checksums() + lock.verify_content_hash()
        record("lock", "fail" if problems else "pass",
               f"{len(problems)} problem(s)" if problems else
               f"{len(lock.packages)} package(s) verified")

    # 6. audit (advisories)
    if skip["audit"]:
        record("audit", "skip", "--no-audit")
    elif lock is None:
        record("audit", "skip", "no lockfile")
    else:
        try:
            findings = _scan(lock, load_advisories(""))
        except AuditError as exc:
            record("audit", "fail", str(exc))
        else:
            record("audit", "fail" if findings else "pass",
                   f"{len(findings)} advisory match(es)")

    # 7. sbom (generate + count, no write)
    if skip["sbom"]:
        record("sbom", "skip", "--no-sbom")
    else:
        from . import __version__ as _v
        try:
            manifest = NoviumManifest.load(p_dir)
            doc = build_sbom(manifest, lock or Lockfile(), tool_version=str(_v))
            record("sbom", "pass", f"{len(doc.get('components', []))} component(s)")
        except Exception as exc:
            record("sbom", "fail", str(exc))

    failed = [s for s in stages if s["status"] == "fail"]
    _silence.close()
    ok = not failed
    if json_out:
        print(json.dumps({"ok": ok, "stages": stages}, indent=2, sort_keys=True))
        return 0 if ok else 1
    print(f"nupm ci - {p_dir}")
    marks = {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}
    for s in stages:
        print(f"  [{marks[s['status']]:4}] {s['stage']:7} {s['detail']}")
    print(f"ci: {'PASS' if ok else 'FAIL'} "
          f"({sum(1 for s in stages if s['status'] != 'fail')}/{len(stages)} stages ok)")
    return 0 if ok else 1


def cmd_env(args: argparse.Namespace) -> int:
    """Isolated environment management: create / show / activate / clean / run."""
    from .env import EnvironmentManager

    # argparse.REMAINDER greedily captures trailing options, so re-split them:
    # everything after `--` is the run-command; known flags before it are env's.
    extra = list(getattr(args, "extra", []) or [])
    head, command = extra, []
    if "--" in extra:
        idx = extra.index("--")
        head, command = extra[:idx], extra[idx + 1:]
    leftover: list[str] = []
    i = 0
    while i < len(head):
        tok = head[i]
        if tok == "--path" and i + 1 < len(head):
            args.path = head[i + 1]
            i += 2
        elif tok.startswith("--path="):
            args.path = tok.split("=", 1)[1]
            i += 1
        elif tok == "--venv":
            args.venv = True
            i += 1
        elif tok == "--dry-run":
            args.dry_run = True
            i += 1
        else:
            leftover.append(tok)
            i += 1
    args.extra = command or leftover

    p_dir = Path(getattr(args, "path", ".") or ".").resolve()
    mgr = EnvironmentManager(p_dir)

    if args.action == "create":
        descriptor, _written = mgr.create(venv=getattr(args, "venv", False),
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

    if args.action == "run":
        from .env import apply_to_environ

        extra = [t for t in (getattr(args, "extra", []) or []) if t != "--"]
        if not extra:
            print("usage: nupm env run -- <command> [args...]", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would run: {' '.join(extra)}  (.novium/env)")
            return 0
        loaded = mgr.load_descriptor()
        if loaded is None:
            created, _ = mgr.create(venv=False, dry_run=True)
            print("nupm env run: no materialized environment; using a derived one "
                  "(run `nupm env create` to persist it)")
            env = apply_to_environ(created.to_dict())
        else:
            env = apply_to_environ(loaded)
        import subprocess as _sp
        print(f"$ {' '.join(extra)}  (.novium/env)")
        try:
            return _sp.run(extra, cwd=p_dir, env=env).returncode
        except FileNotFoundError as exc:
            print(f"nupm env run: {exc}", file=sys.stderr)
            return 1

    if args.action == "clean":
        removed = mgr.clean()
        print("Environment removed." if removed else "No environment to remove.")
        return 0
    return 1


def cmd_keygen(args: argparse.Namespace) -> int:
    """Generate an Ed25519 signing keypair for publishing signed registries."""
    from .signing import crypto_available, generate_keypair

    if bool(getattr(args, "dry_run", False)):
        out = Path(args.out or ".").resolve()
        print(f"[dry-run] would generate signing keypair in {out}")
        return 0
    if not crypto_available():
        print("nupm: signing requires 'cryptography' "
              "(pip install 'novium-upm[signing]')", file=sys.stderr)
        return 2
    out = Path(args.out or ".").resolve()
    out.mkdir(parents=True, exist_ok=True)
    kp = generate_keypair()
    (out / "novium-signing.key").write_text(kp.private_key + "\n", encoding="utf-8")
    (out / "novium-signing.pub").write_text(kp.public_key + "\n", encoding="utf-8")
    print(f"generated signing keypair in {out}")
    print(f"  private key: {out / 'novium-signing.key'}  (keep secret)")
    print(f"  public key:  {out / 'novium-signing.pub'}")
    print(f"  key id:      {kp.key_id}")
    return 0


def cmd_sign_index(args: argparse.Namespace) -> int:
    """Sign a local registry.json in place with an Ed25519 private key."""
    from .signing import crypto_available, sign_index

    if not crypto_available():
        print("nupm: signing requires 'cryptography'", file=sys.stderr)
        return 2
    reg_dir = Path(args.registry_dir).resolve()
    index_file = reg_dir / "registry.json"
    key_file = Path(args.key).resolve()
    if not index_file.is_file():
        print(f"nupm: no registry.json in {reg_dir}", file=sys.stderr)
        return 1
    if not key_file.is_file():
        print(f"nupm: signing key not found: {key_file}", file=sys.stderr)
        return 1
    if bool(getattr(args, "dry_run", False)):
        print(f"[dry-run] would sign {index_file} "
              f"(publisher={args.publisher or '(none)'})")
        return 0
    private_key = key_file.read_text(encoding="utf-8").strip()
    index = json.loads(index_file.read_text(encoding="utf-8"))
    signed = sign_index(index, private_key, publisher=args.publisher or "")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=reg_dir, delete=False) as tf:
        tf.write(json.dumps(signed, indent=2, sort_keys=True) + "\n")
        temp_path = Path(tf.name)
    temp_path.replace(index_file)
    print(f"signed {index_file} (publisher={args.publisher or '(none)'})")
    return 0


def cmd_trust(args: argparse.Namespace) -> int:
    """Manage the TOFU trust store of pinned publisher keys."""
    from .signing import TrustError, default_trust_store

    store = default_trust_store()
    if args.action == "list":
        data = store.as_dict()
        print(f"trust store: {store.path}")
        if not data["publishers"] and not data["keys"]:
            print("  (empty)")
        for pub, kid in sorted(data["publishers"].items()):
            print(f"  {pub} -> {kid}")
        return 0
    if args.action == "add":
        if not args.publisher or not args.key:
            print("usage: nupm trust add <publisher> <public-key>", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would pin publisher {args.publisher}")
            return 0
        kid = store.pin_publisher(args.publisher, args.key)
        print(f"pinned publisher {args.publisher} -> {kid}")
        return 0
    if args.action == "rotate":
        if not args.publisher or not args.key:
            print("usage: nupm trust rotate <publisher> <new-public-key>", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would rotate publisher {args.publisher}")
            return 0
        try:
            old_kid, new_kid = store.rotate_publisher(args.publisher, args.key)
        except TrustError as exc:
            print(f"nupm trust rotate: {exc}", file=sys.stderr)
            return 1
        if old_kid == new_kid:
            print(f"publisher {args.publisher} already pins {new_kid} (no change)")
            return 0
        print(f"rotated publisher {args.publisher}: {old_kid} -> {new_kid}")
        return 0
    if args.action == "remove":
        if not args.publisher:
            print("usage: nupm trust remove <publisher>", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would remove publisher pin {args.publisher}")
            return 0
        removed = store.remove_publisher(args.publisher)
        print(f"removed {args.publisher}" if removed else f"no pin for {args.publisher}")
        return 0
    return 2


def cmd_register_local(args: argparse.Namespace) -> int:
    """Register a local file or directory as a watched source.

    Once registered, ``nupm register sync`` re-installs it into every project
    that uses it whenever the file changes.
    """
    try:
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would register local source '{args.name}' "
                  f"-> {args.path}")
            return 0
        src = register_source(args.name, args.path, "local")
    except ValueError as exc:
        print(f"nupm register-local: {exc}", file=sys.stderr)
        return 1
    short = src.checksum[:12]
    print(f"Registered local source '{src.name}' -> {src.source} "
          f"(checksum {short}...).")
    print("  Use `nupm add <name>` to depend on it, and `nupm register sync` "
          "to propagate future changes.")
    return 0


def cmd_register_cloud(args: argparse.Namespace) -> int:
    """Register a cloud URL as a watched source.

    Once registered, ``nupm register sync`` re-installs it into every project
    that uses it whenever the remote artifact changes.
    """
    try:
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would register cloud source '{args.name}' "
                  f"-> {args.url}")
            return 0
        src = register_source(args.name, args.url, "cloud")
    except ValueError as exc:
        print(f"nupm register-cloud: {exc}", file=sys.stderr)
        return 1
    short = src.checksum[:12]
    print(f"Registered cloud source '{src.name}' -> {src.source} "
          f"(checksum {short}...).")
    print("  Use `nupm add <name>` to depend on it, and `nupm register sync` "
          "to propagate future changes.")
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    """Manage registered sources: list, sync, remove."""
    action = args.action
    if action == "list":
        sources = list_sources()
        if not sources:
            print("No registered sources.")
            print("  Register one with: nupm register-local <name> <path>")
            print("  or:                nupm register-cloud <name> <url>")
            return 0
        print("Registered sources:")
        for src in sources:
            usage = len(src.used_by)
            print(f"  {src.name} [{src.kind}] -> {src.source}"
                  f"  (used by {usage} project(s), "
                  f"checksum {src.checksum[:12]}...)")
            if src.last_synced:
                print(f"      last synced: {src.last_synced}")
        return 0

    if action == "sync":
        if bool(getattr(args, "dry_run", False)):
            print("[dry-run] would sync registered sources into their projects")
            return 0
        return sync_sources(json_out=bool(getattr(args, "json", False)))

    if action == "watch":
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would watch sources every "
                  f"{max(1, int(getattr(args, 'interval', 5) or 5))}s")
            return 0
        interval = max(1, int(getattr(args, "interval", 5) or 5))
        print(f"nupm register: watching sources every {interval}s (Ctrl-C to stop)")
        try:
            while True:
                sync_sources(json_out=bool(getattr(args, "json", False)))
                time.sleep(interval)
        except KeyboardInterrupt:
            print("\nnupm register: watch stopped.")
            return 0

    if action == "remove":
        name = args.name
        if not name:
            print("nupm register remove: source name required.", file=sys.stderr)
            return 2
        if bool(getattr(args, "dry_run", False)):
            print(f"[dry-run] would remove registered source '{name}'")
            return 0
        if remove_source(name):
            print(f"nupm register: removed source '{name}'.")
            return 0
        print(f"nupm register: source '{name}' not found.", file=sys.stderr)
        return 1

    print(f"nupm register: unknown action '{action}'.", file=sys.stderr)
    return 2


def cmd_why_not(args: argparse.Namespace) -> int:
    """Explain whether a package version is installable in this project."""
    from .why import explain, explain_spec

    spec = (args.spec or "").strip()
    if not spec:
        print("nupm why-not: a spec is required (e.g. name@1.2.0)", file=sys.stderr)
        return 2
    project = Path(getattr(args, "path", ".") or ".").resolve()
    registry = getattr(args, "registry", "") or ""
    if getattr(args, "json", False):
        print(json.dumps(explain_spec(spec, project, registry),
                         indent=2, sort_keys=True))
    else:
        print(explain(spec, project, registry))
    return 0

