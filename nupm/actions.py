"""Smart build + run actions (auto-sync deps first)."""
from __future__ import annotations
import subprocess, sys
from pathlib import Path

def do_build(project_dir: Path, profile: str = "release", registry_url: str = "",
             no_sync: bool = False) -> int:
    from .smart import ensure_synced, detect_run_plan, stamp_lockfile, _run_shell
    from .builders import ProjectBuilder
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
        return rc
    res = ProjectBuilder.build(project_dir, profile=profile)
    print(res.output[-3000:] if res.output else ("ok (" + res.system + ")"))
    if res.success:
        stamp_lockfile(project_dir)
        print(f"nupm b: build ok [{res.system}]")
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
           registry_url: str = "", no_sync: bool = False) -> int:
    from .smart import ensure_synced, detect_run_plan, _run_shell
    extra_args = extra_args or []
    if not no_sync:
        rc = ensure_synced(project_dir, registry_url)
        if rc != 0:
            return rc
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
        return _run_shell(base, project_dir)
    system = plan.get("system", "")
    try:
        if system == "python":
            cmd = _python_entry(project_dir, extra_args)
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir).returncode
        if system == "go":
            cmd = ["go", "run", ".", *extra_args]
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir).returncode
        if system == "cargo":
            cmd = ["cargo", "run", "--release", *extra_args]
            print(f"$ {' '.join(cmd)}")
            return subprocess.run(cmd, cwd=project_dir).returncode
        if system == "cmake":
            from .builders import ProjectBuilder
            res = ProjectBuilder.build(project_dir, profile="release")
            if not res.success:
                print(res.output[-3000:], file=sys.stderr)
                return res.returncode or 1
            build_root = (project_dir / "build").resolve()
            exes = list(build_root.rglob("*.exe")) if build_root.is_dir() else []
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
                return subprocess.run(cmd, cwd=project_dir).returncode
            print("nupm r: built, no .exe under build/ - set ecosystem.nupm.run")
            return 0
    except Exception as exc:
        print(f"nupm r: failed: {exc}", file=sys.stderr)
        return 1
    print("nupm r: nothing runnable - add ecosystem.nupm.run e.g. python app.py")
    return 1
