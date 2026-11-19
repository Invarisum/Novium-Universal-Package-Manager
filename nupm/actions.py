"""Smart build + run actions (auto-sync deps first)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _isolated_env(project_dir: Path, use_env: bool) -> dict[str, str] | None:
    """Return the project's isolated environment, or None if unavailable.

    Uses the descriptor materialized by ``nupm env create`` (``.novium/env``);
    when absent, callers fall back to the ambient process environment.
    """
    if not use_env:
        return None
    try:
        from .env import DESCRIPTOR_NAME, EnvironmentManager, apply_to_environ
        env_json = EnvironmentManager(project_dir).env_dir / DESCRIPTOR_NAME
        if not env_json.is_file():
            return None
        descriptor = json.loads(env_json.read_text(encoding="utf-8"))
        return apply_to_environ(descriptor)
    except Exception:
        return None


def do_build(project_dir: Path, profile: str = "release", registry_url: str = "",
             no_sync: bool = False) -> int:
    import time

    started = time.monotonic()

    def _summary() -> None:
        try:
            from .ux import note, seconds

            note(f"nupm b: build finished in {seconds(started)}")
        except Exception:
            pass

    from .builders import ProjectBuilder
    from .smart import _run_shell, detect_run_plan, ensure_synced, stamp_lockfile
    if profile not in ("release", "debug"):
        print(f"nupm b: invalid profile {profile!r} (use 'release' or 'debug')",
              file=sys.stderr)
        return 2
    if not no_sync:
        rc = ensure_synced(project_dir, registry_url)
        if rc != 0:
            return rc
    plan = detect_run_plan(project_dir)
    if plan.get("build_cmd"):
        rc = _run_shell(plan["build_cmd"], project_dir)
        if rc == 0:
            stamp_lockfile(project_dir)
            _summary()
        return rc
    res = ProjectBuilder.build(project_dir, profile=profile)
    print(res.output[-3000:] if res.output else ("ok (" + res.system + ")"))
    if res.success:
        stamp_lockfile(project_dir)
        print(f"nupm b: build ok [{res.system}]")
        _summary()
        return 0
    print(f"nupm b: FAILED [{res.system}] rc={res.returncode}", file=sys.stderr)
    return res.returncode or 1

def _python_entry(project_dir: Path, extra: list[str]):
    from .smart import _load_manifest_dict
    m = _load_manifest_dict(project_dir)
    for key in ("app.py", "main.py", "cli.py", "server.py"):
        if (project_dir / key).is_file():
            return [sys.executable, key, *extra]
    return [sys.executable, "-m", m.get("name", "app"), *extra]

def do_run(project_dir: Path, extra_args: list[str] | None = None,
           registry_url: str = "", no_sync: bool = False, use_env: bool = True) -> int:
    from .smart import _run_shell, detect_run_plan, ensure_synced
    extra_args = extra_args or []
    if not no_sync:
        rc = ensure_synced(project_dir, registry_url)
        if rc != 0:
            return rc
    child_env = _isolated_env(project_dir, use_env)
    if child_env is not None:
        print("nupm r: using isolated environment (.novium/env)")
    plan = detect_run_plan(project_dir)
    if plan.get("run_cmd"):
        base = plan["run_cmd"]
        if extra_args:
            from .smart import quote_args
            try:
                base += " " + quote_args(extra_args)
            except ValueError as exc:
                print(f"nupm r: rejected argument: {exc}", file=sys.stderr)
                return 2
        return _run_shell(base, project_dir, env=child_env)
    system = plan.get("system", "")
    try:
        if system == "python":
            cmd = _python_entry(project_dir, extra_args)
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir, env=child_env).returncode
        if system == "go":
            cmd = ["go", "run", ".", *extra_args]
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir, env=child_env).returncode
        if system == "cargo":
            cmd = ["cargo", "run", "--release", *extra_args]
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir, env=child_env).returncode
        if system == "cmake":
            from .builders import ProjectBuilder
            res = ProjectBuilder.build(project_dir, profile="release")
            if not res.success:
                print(res.output[-3000:], file=sys.stderr)
                return res.returncode or 1
            build_root = (project_dir / "build").resolve()
            if build_root.is_dir():
                exes = [p for p in build_root.rglob("*")
                        if p.is_file() and (p.suffix.lower() == ".exe" or os.access(p, os.X_OK))]
            else:
                exes = []
            # Confinement: only ever launch executables that resolve inside
            # build/ (blocks planted symlinks pointing outside the project).
            safe_exes = []
            for e in exes:
                try:
                    e.resolve().relative_to(build_root)
                    safe_exes.append(e)
                except ValueError:
                    print(f"nupm r: skipping exe outside build/: {e}",
                          file=sys.stderr)
            if safe_exes:
                exe = sorted(safe_exes, key=lambda p: p.stat().st_mtime,
                             reverse=True)[0]
                cmd = [str(exe), *extra_args]
                print(f"$ {' '.join(cmd)}")
                return subprocess.run(cmd, cwd=project_dir, env=child_env).returncode
            print("nupm r: built, no .exe under build/ - set ecosystem.nupm.run")
            return 0
    except Exception as exc:
        print(f"nupm r: failed: {exc}", file=sys.stderr)
        return 1
    print("nupm r: nothing runnable - add ecosystem.nupm.run e.g. python app.py")
    return 1
