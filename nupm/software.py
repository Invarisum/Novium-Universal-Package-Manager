"""Software accounting, recommendations and external-tool orchestration.

NUPM does not try to replace cmake, gcc, ninja, cargo, pip, uv, go or apt. It
*knows* about them: detects what is installed, keeps a global ledger plus a
per-project record, recommends missing/outdated tools, and can delegate work
to them with the project's isolated NUPM environment applied. Optional shims
in ``.novium/toolchain/bin`` let those tools run "through" NUPM continuously.

No automatic installs happen here: recommendations always report the command a
user can run themselves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LEDGER_NAME = "installed.json"
TOOLCHAIN_REL = Path(".novium") / "toolchain" / "bin"
_VERSION_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    exe: str
    kind: str
    backend: str
    version_args: tuple[str, ...] = ("--version",)
    install_hint: str = ""
    upgrade_hint: str = ""


#: Tools NUPM coordinates with. ``apt`` is detection-only (no sudo automation).
TOOLS: dict[str, ToolSpec] = {
    "cmake": ToolSpec("cmake", "cmake", "build", "apt",
                      install_hint="apt install cmake  |  pip install cmake",
                      upgrade_hint="apt upgrade cmake  |  pip install --upgrade cmake"),
    "gcc": ToolSpec("gcc", "gcc", "compiler", "apt",
                    install_hint="apt install gcc  (or install the dev profile)",
                    upgrade_hint="apt upgrade gcc"),
    "g++": ToolSpec("g++", "g++", "compiler", "apt",
                    install_hint="apt install g++",
                    upgrade_hint="apt upgrade g++"),
    "ninja": ToolSpec("ninja", "ninja", "build", "apt",
                      install_hint="apt install ninja-build  |  pip install ninja",
                      upgrade_hint="apt upgrade ninja-build  |  pip install --upgrade ninja"),
    "cargo": ToolSpec("cargo", "cargo", "build", "cargo",
                      install_hint="rustup (https://rustup.rs)  |  nupm i rust",
                      upgrade_hint="rustup update"),
    "rustc": ToolSpec("rustc", "rustc", "compiler", "cargo",
                      install_hint="rustup (https://rustup.rs)",
                      upgrade_hint="rustup update"),
    "pip": ToolSpec("pip", "pip", "python", "pip",
                    install_hint="python -m ensurepip  |  nupm i python",
                    upgrade_hint="python -m pip install --upgrade pip"),
    "uv": ToolSpec("uv", "uv", "python", "uv",
                   install_hint="pip install uv  |  nupm i uv",
                   upgrade_hint="pip install --upgrade uv"),
    "go": ToolSpec("go", "go", "build", "go", version_args=("version",),
                   install_hint="apt install golang-go  |  nupm i go",
                   upgrade_hint="apt upgrade golang-go"),
    "apt": ToolSpec("apt", "apt-get", "system", "apt",
                    version_args=("--version",),
                    install_hint="provided by Debian/Ubuntu base image",
                    upgrade_hint="apt update && apt upgrade"),
    "python": ToolSpec("python", "python", "python", "nupm",
                       install_hint="nupm i python",
                       upgrade_hint="use your OS package manager or pyenv"),
    "git": ToolSpec("git", "git", "vcs", "apt",
                    install_hint="apt install git  |  nupm i git",
                    upgrade_hint="apt upgrade git"),
    "make": ToolSpec("make", "make", "build", "apt",
                     install_hint="apt install make",
                     upgrade_hint="apt upgrade make"),
    "ctest": ToolSpec("ctest", "ctest", "test", "apt",
                      install_hint="ships with cmake",
                      upgrade_hint="follow cmake upgrade"),
}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as tf:
        json.dump(payload, tf, indent=2, sort_keys=True)
        tf.write("\n")
        tmp = Path(tf.name)
    tmp.replace(path)
    try:
        from .guard import harden_permissions

        harden_permissions(path)
        harden_permissions(path.parent)
    except Exception:
        pass


def _empty_ledger() -> dict[str, Any]:
    return {"schema_version": 1, "updated_at": _now(),
            "tools": {}, "packages": {}, "projects": {}}


def global_ledger_path() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    return (Path(root).expanduser() if root else Path.home() / ".novium") / LEDGER_NAME


def project_ledger_path(project_dir: Path | str) -> Path:
    return Path(project_dir) / ".novium" / LEDGER_NAME


def load_ledger(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_ledger()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty_ledger()
        for key in ("tools", "packages", "projects"):
            if not isinstance(data.get(key), dict):
                data[key] = {}
        data.setdefault("schema_version", 1)
        return data
    except Exception:
        return _empty_ledger()


def save_ledger(path: Path, data: dict[str, Any]) -> None:
    data["updated_at"] = _now()
    _atomic_write(path, data)


def parse_version(text: str) -> str:
    match = _VERSION_RE.search(str(text or ""))
    return match.group(1) if match else ""


def detect_tool(name: str) -> dict[str, Any] | None:
    """Detect one tool by name; returns None when not on PATH."""
    spec = TOOLS.get(name)
    if spec is None:
        return None
    exe = shutil.which(spec.exe)
    if not exe:
        return None
    text = ""
    try:
        proc = subprocess.run([exe, *spec.version_args], capture_output=True,
                              text=True, timeout=8, check=False)
        text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    except Exception:
        pass
    return {
        "name": spec.name, "exe": spec.exe, "path": exe,
        "kind": spec.kind, "backend": spec.backend,
        "version": parse_version(text), "detected_at": _now(),
    }


_DETECT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DETECT_TTL = 30.0
# A disk cache is what actually helps: the in-process cache above is cold on
# every CLI invocation, so b/r/t/quickstart used to spawn 9-14 ``--version``
# subprocesses each time (~0.7-0.9 s). Paths are part of the signature, so
# installing a new tool invalidates the cache immediately.
_DETECT_DISK_TTL = 6 * 60 * 60


def _detection_cache_path() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    return (Path(root).expanduser() if root else Path.home() / ".novium") / "tool-detection.json"


def _detection_signature(ordered: list[str]) -> str:
    return "|".join(
        f"{name}={shutil.which(TOOLS[name].exe) or ''}"
        for name in ordered if name in TOOLS
    )


def _load_detection_cache(signature: str) -> dict[str, Any] | None:
    try:
        data = json.loads(_detection_cache_path().read_text(encoding="utf-8"))
        if (data.get("signature") != signature
                or time.time() - float(data.get("stored_at", 0)) > _DETECT_DISK_TTL):
            return None
        tools = data.get("tools")
        return tools if isinstance(tools, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _save_detection_cache(signature: str, tools: dict[str, Any]) -> None:
    path = _detection_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         delete=False) as handle:
            json.dump({"signature": signature, "stored_at": time.time(), "tools": tools},
                      handle, indent=2, sort_keys=True)
            tmp = Path(handle.name)
        tmp.replace(path)
    except OSError:
        pass


def clear_cache() -> None:
    """Forget cached detections (useful in tests or after installing a tool)."""
    _DETECT_CACHE.clear()
    import contextlib

    with contextlib.suppress(OSError):
        _detection_cache_path().unlink()


def detect_tools(names: list[str] | None = None,
                 refresh: bool = False) -> dict[str, Any]:
    ordered = sorted(names or TOOLS)
    key = ",".join(ordered)
    cached = _DETECT_CACHE.get(key)
    if not refresh and cached:
        if time.monotonic() - cached[0] < _DETECT_TTL:
            # Deep copy: callers (scan) annotate entries with used_by/first_detected_at.
            return deepcopy(cached[1])
    elif not refresh:
        # Disk cache is consulted only on the first detection in a process; an
        # in-process TTL expiry must re-probe (and stay observable by callers).
        disk = _load_detection_cache(_detection_signature(ordered))
        if disk is not None:
            result = deepcopy(disk)
            _DETECT_CACHE[key] = (time.monotonic(), deepcopy(result))
            return result
    result = {}
    # Probes spawn `<tool> --version` subprocesses; run them concurrently
    # so a cold detection costs roughly the slowest single probe instead
    # of the sum of all of them (keeps `toolchain detect` well under 500 ms).
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(8, len(ordered) or 1)) as pool:
        for name, info in zip(ordered, pool.map(detect_tool, ordered), strict=True):
            if info is not None:
                result[name] = info
    _DETECT_CACHE[key] = (time.monotonic(), deepcopy(result))
    _save_detection_cache(_detection_signature(ordered), result)
    return result


def _project_packages(project_dir: Path | None) -> dict[str, str]:
    """NUPM-managed packages for a project, as name -> version."""
    if project_dir is None:
        return {}
    try:
        from .lockfile import Lockfile

        lock = Lockfile.load(project_dir)
        if lock:
            return {e.name: str(e.version) for e in lock.packages.values()}
    except Exception:
        pass
    return {}


def scan(project_dir: Path | str | None = None, save: bool = True,
         tool_names: list[str] | None = None) -> dict[str, Any]:
    """Detect tools, merge into the global ledger and per-project record."""
    project = Path(project_dir).resolve() if project_dir else None
    global_path = global_ledger_path()
    ledger = load_ledger(global_path)
    before_global = deepcopy(ledger)
    detected = detect_tools(tool_names)
    for name, info in detected.items():
        old = ledger["tools"].get(name, {})
        if (old.get("version") == info.get("version")
                and old.get("path") == info.get("path")):
            info["detected_at"] = old.get("detected_at") or info["detected_at"]
        info["first_detected_at"] = old.get("first_detected_at") or info["detected_at"]
        users = list(old.get("used_by") or [])
        if project is not None:
            key = str(project)
            if key not in users:
                users.append(key)
        info["used_by"] = users
        ledger["tools"][name] = info

    if project is not None:
        packages = _project_packages(project)
        project_data = load_ledger(project_ledger_path(project))
        before_project = deepcopy(project_data)
        project_data["packages"] = packages
        project_data["tools"] = detected
        project_data["project"] = str(project)
        if save and project_data != before_project:
            save_ledger(project_ledger_path(project), project_data)
        key = str(project)
        summary = {"packages": len(packages), "tools": sorted(detected)}
        previous = ledger["projects"].get(key) or {}
        if all(previous.get(k) == v for k, v in summary.items()):
            summary["seen_at"] = previous.get("seen_at") or _now()
        else:
            summary["seen_at"] = _now()
        ledger["projects"][key] = summary

    # Detailed per-project records live beside each project; the global ledger
    # keeps a summary plus the packages previously recorded through NUPM. Skip
    # the atomic rewrite (and its fsync work) when nothing actually changed.
    if save and ledger != before_global:
        save_ledger(global_path, ledger)
    return ledger


def project_needs(project_dir: Path | str) -> dict[str, str]:
    """Infer required tools from project files -> tool name -> reason."""
    root = Path(project_dir)
    needs: dict[str, str] = {}
    if (root / "CMakeLists.txt").is_file():
        needs["cmake"] = "CMakeLists.txt present"
        needs["gcc"] = "CMake C/C++ project needs a compiler"
        needs["ninja"] = "Ninja is the recommended CMake generator"
        needs["ctest"] = "CTest runs the project's tests"
    if (root / "Cargo.toml").is_file():
        needs["cargo"] = "Cargo.toml present"
        needs["rustc"] = "Rust project needs the compiler"
    if (root / "go.mod").is_file():
        needs["go"] = "go.mod present"
    if (root / "pyproject.toml").is_file() or (root / "setup.py").is_file():
        needs["python"] = "Python project"
        needs["pip"] = "Python dependency installation"
        if (root / "uv.lock").is_file():
            needs["uv"] = "uv.lock present"
    if (root / "Makefile").is_file():
        needs["make"] = "Makefile present"
    if list(root.glob("*.nom")) or list(root.glob("*.nom")):
        needs["cmake"] = needs.get("cmake", "Novium-language native builds use CMake")
    return needs


def _upgrade_suggestions(ledger: dict[str, Any], project_dir: Path | None,
                         registry_url: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    packages = (_project_packages(project_dir) if project_dir
                else dict(ledger.get("packages") or {}))
    if packages:
        try:
            from .manifest import SemVer
            from .registry import PackageRegistry

            reg = PackageRegistry(registry_url)
            for name, current in sorted(packages.items()):
                try:
                    installed = SemVer.parse(current)
                except Exception:
                    # A single malformed locked version must not suppress
                    # upgrade advice for every other package.
                    continue
                try:
                    versions = reg.get_package_versions(name)
                except Exception:
                    continue
                candidates: list[SemVer] = []
                for value in versions:
                    try:
                        candidates.append(SemVer.parse(str(value)))
                    except Exception:
                        continue
                if not candidates:
                    continue
                newest = max(candidates)
                if newest > installed:
                    out.append({"kind": "package", "name": name,
                                "current": current, "available": str(newest),
                                "hint": f"nupm add {name}@^{newest}"})
        except Exception:
            pass
    for name in sorted(ledger.get("tools") or {}):
        spec = TOOLS.get(name)
        if spec is None or not spec.upgrade_hint:
            continue
        out.append({"kind": "tool", "name": name,
                    "current": (ledger["tools"][name] or {}).get("version", ""),
                    "hint": spec.upgrade_hint})
    return out


def recommend(project_dir: Path | str | None = None, registry_url: str = "",
              save: bool = False) -> dict[str, Any]:
    """Missing-tool and upgrade recommendations based on the ledger + project."""
    project = Path(project_dir).resolve() if project_dir else None
    ledger = scan(project, save=save)
    detected = ledger["tools"]
    needs = project_needs(project) if project else {}
    missing: list[dict[str, Any]] = []
    for name, reason in sorted(needs.items()):
        if name in detected:
            continue
        spec = TOOLS.get(name)
        missing.append({
            "name": name,
            "reason": reason,
            "kind": spec.kind if spec else "unknown",
            "backend": spec.backend if spec else "",
            "hint": spec.install_hint if spec else f"install {name}",
        })
    return {
        "ok": not missing,
        "detected": {name: info.get("version", "") for name, info in sorted(detected.items())},
        "missing": missing,
        "upgrades": _upgrade_suggestions(ledger, project, registry_url),
    }


def tool_env(project_dir: Path | str | None = None) -> dict[str, str]:
    """Environment with the project's .novium/env applied, if available."""
    env = dict(os.environ)
    if project_dir is None:
        return env
    try:
        from .env import EnvironmentManager, apply_to_environ

        descriptor = EnvironmentManager(project_dir).load_descriptor()
        if descriptor:
            env = apply_to_environ(descriptor, env)
    except Exception:
        pass
    return env


def exec_tool(tool: str, args: list[str], project_dir: Path | str | None = None,
              use_env: bool = True) -> int:
    """Delegate to an external tool with the NUPM environment applied."""
    spec = TOOLS.get(tool)
    if spec is None:
        print(f"nupm software: unknown tool '{tool}'", file=sys.stderr)
        return 2
    exe = shutil.which(spec.exe)
    if not exe:
        print(f"nupm software: '{spec.exe}' not found on PATH", file=sys.stderr)
        return 127
    env = tool_env(project_dir) if use_env else dict(os.environ)
    cwd = str(project_dir) if project_dir else None
    try:
        return int(subprocess.run([exe, *args], cwd=cwd, env=env,
                                  check=False).returncode)
    except OSError as exc:
        print(f"nupm software: could not run {spec.exe}: {exc}", file=sys.stderr)
        return 1


def shim_dir(project_dir: Path | str) -> Path:
    return Path(project_dir) / TOOLCHAIN_REL


def materialize_shims(project_dir: Path | str) -> list[Path]:
    """Create per-project wrappers that apply the NUPM env before each tool."""
    root = Path(project_dir)
    shims = shim_dir(root)
    shims.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, info in sorted(detect_tools().items()):
        target = info["path"]
        activate = root / ".novium" / "env"
        script_posix = (
            "#!/bin/sh\n"
            f'. "{activate / "activate.sh"}" 2>/dev/null || true\n'
            f'exec "{target}" "$@"\n'
        )
        (shims / name).write_text(script_posix, encoding="utf-8")
        (shims / name).chmod(0o755)
        written.append(shims / name)
        (shims / f"{name}.cmd").write_text(
            "@echo off\r\n"
            f'call "{activate / "activate.cmd"}" >nul 2>&1\r\n'
            f'"{target}" %*\r\n', encoding="utf-8")
        written.append(shims / f"{name}.cmd")
    # Make the shim directory part of the isolated environment's PATH.
    try:
        from .env import EnvironmentManager

        EnvironmentManager(root).create()
    except Exception:
        pass
    return written


__all__ = [
    "TOOLS",
    "ToolSpec",
    "clear_cache",
    "detect_tool",
    "detect_tools",
    "exec_tool",
    "global_ledger_path",
    "load_ledger",
    "materialize_shims",
    "project_ledger_path",
    "project_needs",
    "recommend",
    "save_ledger",
    "scan",
    "shim_dir",
]
