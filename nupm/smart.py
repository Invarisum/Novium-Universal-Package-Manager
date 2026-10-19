"""Smart build/run + self-update engine for NUPM (part 1: sync + plans)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def _manifest_path(project_dir: Path) -> Path | None:
    for cand in ("novium.json", "nupm.json"):
        p = project_dir / cand
        if p.is_file():
            return p
    return None

def _lock_path(project_dir: Path) -> Path | None:
    for cand in ("novium.lock.json", "novium.lock", "nupm.lock.json"):
        p = project_dir / cand
        if p.is_file():
            return p
    return None

def manifest_fingerprint(project_dir: Path) -> str:
    mp = _manifest_path(project_dir)
    if not mp:
        return ""
    try:
        return hashlib.sha256(mp.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""

def needs_sync(project_dir: Path) -> tuple[bool, str]:
    mp = _manifest_path(project_dir)
    if not mp:
        return False, "no manifest"
    lp = _lock_path(project_dir)
    if not lp:
        return True, "no lockfile - first build"
    try:
        if mp.stat().st_mtime > lp.stat().st_mtime:
            return True, "novium.json newer than lockfile"
    except OSError:
        return True, "stat failed"
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
        locked_fp = str(data.get("manifestFingerprint", ""))
        if locked_fp and locked_fp != manifest_fingerprint(project_dir):
            return True, "dependencies changed since last sync"
    except Exception:
        pass
    return False, "up to date"

def stamp_lockfile(project_dir: Path) -> None:
    lp = _lock_path(project_dir)
    if not lp:
        return
    import tempfile
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
        data["manifestFingerprint"] = manifest_fingerprint(project_dir)
        payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
        # Atomic replace: never leave a half-written lockfile behind.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8",
                                         dir=lp.parent, delete=False) as tf:
            tf.write(payload)
            tmp = Path(tf.name)
        tmp.replace(lp)
    except Exception:
        with contextlib.suppress(Exception):
            tmp.unlink(missing_ok=True)  # type: ignore[possibly-undefined]

def ensure_synced(project_dir: Path, registry_url: str = "") -> int:
    from .install import execute_install
    need, reason = needs_sync(project_dir)
    if not need:
        return 0
    print(f"nupm: deps stale ({reason}) - auto-syncing...")
    rc = execute_install(project_dir, registry_url=registry_url)
    if rc == 0:
        stamp_lockfile(project_dir)
    return rc

def _load_manifest_dict(project_dir: Path) -> dict[str, Any]:
    mp = _manifest_path(project_dir)
    if mp:
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


#: Task name -> manifest ``ecosystem.nupm`` keys that can satisfy it.
TASK_ALIASES: dict[str, tuple[str, ...]] = {
    "run": ("run", "start"),
    "test": ("test", "stress"),
}


def declared_task(project_dir: Path, task: str) -> str:
    """Return a manifest-declared task command (``ecosystem.nupm.<task>``).

    Supports per-project/workspace-member dispatch for ``build``, ``run``,
    ``sync``, ``poll``, ``test``, ``stress``, ``lint``, ``clean`` and ``docs``.
    """
    m = _load_manifest_dict(project_dir)
    eco_nupm = (m.get("ecosystem", {}) or {}).get("nupm", {}) or {}
    if not isinstance(eco_nupm, dict):
        return ""
    for key in TASK_ALIASES.get(task, (task,)):
        val = eco_nupm.get(key, "")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""

def detect_run_plan(project_dir: Path) -> dict[str, Any]:
    m = _load_manifest_dict(project_dir)
    eco_nupm = (m.get("ecosystem", {}) or {}).get("nupm", {}) or {}
    build_cfg = m.get("build", {}) or {}
    plan: dict[str, Any] = {
        "manifest_name": m.get("name", project_dir.name),
        "build_cmd": eco_nupm.get("build", "") or build_cfg.get("command", ""),
        "run_cmd": eco_nupm.get("run", "") or eco_nupm.get("start", ""),
        "system": str(build_cfg.get("system", "") or "").lower(),
    }
    if plan["build_cmd"] or plan["run_cmd"] or plan["system"]:
        return plan
    if (project_dir / "CMakeLists.txt").is_file():
        plan["system"] = "cmake"
    elif (project_dir / "Cargo.toml").is_file():
        plan["system"] = "cargo"
    elif (project_dir / "go.mod").is_file():
        plan["system"] = "go"
    elif (project_dir / "pyproject.toml").is_file() or (project_dir / "setup.py").is_file():
        plan["system"] = "python"
    elif list(project_dir.glob("*.nvm")) or list(project_dir.glob("*.nvi")):
        plan["system"] = "novium-lang"
    return plan

def _nupm_launcher_argv() -> list[str] | None:
    """Return an argv that re-invokes this NUPM, or ``None`` when unknown."""
    found = shutil.which("nupm")
    if found:
        return [found]
    # Source checkout: the launcher scripts sit beside the ``nupm`` package.
    pkg_dir = Path(__file__).resolve().parent
    for cand in (pkg_dir.parent / "novium-upm.py", pkg_dir.parent / "nupm.py"):
        if cand.is_file():
            return [sys.executable, str(cand)]
    return None


def ensure_nupm_launcher() -> str:
    """Make ``nupm`` resolvable on ``PATH`` for member-declared commands.

    Workspace members declare build/run commands such as
    ``nupm workspace build``. When NUPM is itself only run from a source
    checkout (no installed console script) those calls would fail with
    "not recognized". We materialise a small ``nupm`` shim into a stable user
    bin dir and return that dir so callers can prepend it to ``PATH``. Returns
    ``""`` when nothing needs doing (already on PATH, or no launcher found).
    """
    if shutil.which("nupm"):
        return ""
    argv = _nupm_launcher_argv()
    if not argv:
        return ""
    try:
        from .cache import PackageCache
        bindir = PackageCache.default_cache_root().parent / "bin"
        bindir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    try:
        if os.name == "nt":
            body = "@echo off\r\n" + " ".join(f'"{a}"' for a in argv) + " %*\r\n"
            for name in ("nupm.cmd", "nupm.bat"):
                shim = bindir / name
                if not shim.is_file():
                    shim.write_text(body, encoding="utf-8")
        else:
            import shlex
            body = ("#!/bin/sh\nexec "
                    + " ".join(shlex.quote(a) for a in argv) + ' "$@"\n')
            shim = bindir / "nupm"
            if not shim.is_file():
                shim.write_text(body, encoding="utf-8")
                shim.chmod(0o755)
    except OSError:
        return ""
    return str(bindir)


def _run_shell(cmd: str, cwd: Path, env: dict[str, str] | None = None) -> int:
    """Execute a manifest-declared command with v1.0 hardening.

    Rejects NUL bytes, embedded newlines and oversized commands; enforces a
    wall-clock timeout (NOVIUM_CMD_TIMEOUT, default 600s, clamped 10..86400).
    ``env`` (optional) runs the command inside an isolated environment.
    """
    if not isinstance(cmd, str) or not cmd.strip():
        print("nupm: empty command rejected", file=sys.stderr)
        return 2
    if "\x00" in cmd:
        print("nupm: command with NUL byte rejected", file=sys.stderr)
        return 2
    if "\n" in cmd or "\r" in cmd:
        print("nupm: multi-line command rejected (injection guard)", file=sys.stderr)
        return 2
    if len(cmd) > 4096:
        print(f"nupm: command too long ({len(cmd)} > 4096)", file=sys.stderr)
        return 2
    try:
        timeout = int(os.environ.get("NOVIUM_CMD_TIMEOUT", "600"))
    except ValueError:
        timeout = 600
    timeout = max(10, min(timeout, 86400))
    print(f"$ {cmd}")
    shim_dir = ensure_nupm_launcher()
    if shim_dir:
        base = dict(env) if env is not None else dict(os.environ)
        base["PATH"] = shim_dir + os.pathsep + base.get("PATH", "")
        env = base
    try:
        return subprocess.run(cmd, cwd=cwd, shell=True,
                              timeout=timeout, env=env).returncode
    except subprocess.TimeoutExpired:
        print(f"nupm: command timed out after {timeout}s", file=sys.stderr)
        return 124
    except Exception as exc:
        print(f"nupm: run failed: {exc}", file=sys.stderr)
        return 1


def quote_args(args: list[str]) -> str:
    """Quote runtime arguments for safe appending to a shell command.

    Prevents `nupm r -- '& del /f /q C:\\'` style injection into the
    manifest-declared run command. Rejects NUL/newline payloads outright.
    """
    parts: list[str] = []
    for a in args:
        s = str(a)
        if "\x00" in s or "\n" in s or "\r" in s:
            raise ValueError("argument contains NUL or newline")
        if os.name == "nt":
            parts.append('"' + s.replace('"', '""') + '"')
        else:
            import shlex
            parts.append(shlex.quote(s))
    return " ".join(parts)
