"""Environment isolation for NUPM.

v1.0 isolated packages only by placing them under ``.novium/``; nothing ever
materialized a usable, *activated* environment. This module turns the resolved
lockfile plus the handler link maps into a concrete, isolated environment:

* ``.novium/env/env.json`` — a machine-readable descriptor of the environment
  (host identity, env-var sets, path prepends, optional venv location);
* ``.novium/env/activate.ps1`` / ``activate.sh`` / ``activate.cmd`` — drop-in
  activation scripts that prepend the project's bin/lib/python directories and
  set the ``NOVIUM_*`` variables;
* an optional real Python virtual environment (``--venv``) created with the
  running interpreter's ``venv`` module.

The environment is *derived*, never hand-maintained: ``nupm env create`` reads
``novium.lock.json`` and ``.novium-cdeps.json`` and regenerates everything, so
it can be re-run idempotently after any dependency change.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lockfile import Lockfile
from .platform_tag import host_arch, host_platform, python_tag

ENV_DIR_NAME = "env"
DESCRIPTOR_NAME = "env.json"
VENV_DIR_NAME = "venv"

#: Environment variables set (not prepended) when the env is active.
BASE_SET = {
    "NOVIUM_ENV_ACTIVE": "1",
}


@dataclass
class EnvironmentDescriptor:
    """Serializable description of a materialized isolated environment."""
    project: str
    project_dir: str
    env_dir: str
    platform: str
    arch: str
    python: str
    venv: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat())
    set_vars: dict[str, str] = field(default_factory=dict)
    prepend: dict[str, list[str]] = field(default_factory=dict)
    packages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.1",
            "managed_by": "novium-upm",
            "project": self.project,
            "project_dir": self.project_dir,
            "env_dir": self.env_dir,
            "platform": self.platform,
            "arch": self.arch,
            "python": self.python,
            "venv": self.venv,
            "created_at": self.created_at,
            "set": self.set_vars,
            "prepend": self.prepend,
            "packages": self.packages,
        }


def apply_to_environ(descriptor: dict[str, Any], base: dict[str, str] | None = None
                     ) -> dict[str, str]:
    """Return a copy of ``base`` (default ``os.environ``) with the env applied.

    Empty prepend lists still set the key (to ``existing`` or ``""``) so callers
    can always rely on ``env["PATH"]`` being present.
    """
    env = dict(base if base is not None else os.environ)
    for key, val in (descriptor.get("set", {}) or {}).items():
        env[key] = str(val)
    for key, parts in (descriptor.get("prepend", {}) or {}).items():
        clean = [str(p) for p in parts if p]
        existing = env.get(key, "")
        env[key] = os.pathsep.join(clean + ([existing] if existing else []))
    return env


class EnvironmentManager:
    """Creates and inspects the isolated environment for a project."""

    def __init__(self, project_dir: Path | str):
        self.project_dir = Path(project_dir).resolve()
        self.env_dir = self.project_dir / ".novium" / ENV_DIR_NAME

    # --- discovery ---------------------------------------------------------
    def _package_stores(self) -> list[dict[str, Any]]:
        from .cache import local_store_dir

        lock = Lockfile.load(self.project_dir)
        stores: list[dict[str, Any]] = []
        if not lock:
            return stores
        for name, entry in sorted(lock.packages.items()):
            kind = entry.kind or "lang"
            pkg_dir = local_store_dir(self.project_dir, kind, name, entry.version)
            stores.append({
                "key": name,
                "name": entry.name,
                "version": str(entry.version),
                "kind": kind,
                "path": str(pkg_dir),
            })
        return stores

    def _bin_dirs(self, stores: list[dict[str, Any]], venv_dir: Path) -> list[str]:
        bins: list[str] = []
        if venv_dir.is_dir():
            for sub in ("Scripts", "bin"):
                p = venv_dir / sub
                if p.is_dir():
                    bins.append(str(p))
        for s in stores:
            pkg = Path(s["path"])
            for sub in ("bin", "Scripts"):
                p = pkg / sub
                if p.is_dir():
                    bins.append(str(p))
            # Fallback: some manifests declare kind="python" but packages live
            # under the legacy ".novium/packages/{name}/{version}" layout.
            legacy_name = str(s.get("key") or s["name"]).split(":", 1)[-1]
            legacy = (self.project_dir / ".novium" / "packages"
                      / legacy_name / str(s["version"]))
            if legacy.is_dir():
                for sub in ("bin", "Scripts"):
                    p = legacy / sub
                    if p.is_dir():
                        bins.append(str(p))
        return bins

    def _python_dirs(self, stores: list[dict[str, Any]], venv_dir: Path) -> list[str]:
        dirs: list[str] = []
        if venv_dir.is_dir():
            win_sp = venv_dir / "Lib" / "site-packages"
            if win_sp.is_dir():
                dirs.append(str(win_sp))
            # POSIX layout is lib/pythonX.Y/site-packages — glob the version.
            for sp in sorted(venv_dir.glob("lib/python*/site-packages")):
                if sp.is_dir():
                    dirs.append(str(sp))
        for s in stores:
            if s["kind"] == "python":
                dirs.append(s["path"])
        return dirs

    def _library_dirs(self, venv_dir: Path) -> list[str]:
        dirs: list[str] = []
        if venv_dir.is_dir():
            for sub in ("Scripts", "bin", "Lib"):
                p = venv_dir / sub
                if p.is_dir():
                    dirs.append(str(p))
        cdeps = self.project_dir / ".novium-cdeps.json"
        if cdeps.is_file():
            try:
                data = json.loads(cdeps.read_text(encoding="utf-8"))
                dirs.extend(str(d) for d in data.get("library_dirs", []) if d)
            except Exception:
                pass
        return list(dict.fromkeys(dirs))

    # --- materialization ---------------------------------------------------
    def create(self, venv: bool = False, dry_run: bool = False) -> tuple[EnvironmentDescriptor, list[Path]]:
        """Materialize the environment; returns (descriptor, written paths)."""
        from .manifest import ManifestError, NoviumManifest

        try:
            manifest = NoviumManifest.load(self.project_dir)
            project_name = manifest.name
        except ManifestError:
            project_name = self.project_dir.name

        venv_dir = self.env_dir / VENV_DIR_NAME if venv else Path("")
        if venv and not dry_run:
            self._make_venv(venv_dir)

        stores = self._package_stores()
        bins = self._bin_dirs(stores, venv_dir)
        pydirs = self._python_dirs(stores, venv_dir)
        libdirs = self._library_dirs(venv_dir)

        prepend: dict[str, list[str]] = {}
        # Toolchain shims (when present) come first so external tools launched
        # from this project automatically inherit the NUPM-isolated environment.
        shim_bin = self.project_dir / ".novium" / "toolchain" / "bin"
        prepend["PATH"] = ([str(shim_bin)] if shim_bin.is_dir() else []) + bins
        if pydirs:
            prepend["PYTHONPATH"] = pydirs
        if libdirs:
            prepend["LD_LIBRARY_PATH"] = libdirs
            prepend["DYLD_LIBRARY_PATH"] = libdirs

        set_vars = dict(BASE_SET)
        set_vars["NOVIUM_PROJECT_DIR"] = str(self.project_dir)
        set_vars["NOVIUM_ENV_DIR"] = str(self.env_dir)
        set_vars["NOVIUM_PLATFORM"] = host_platform()

        descriptor = EnvironmentDescriptor(
            project=project_name,
            project_dir=str(self.project_dir),
            env_dir=str(self.env_dir),
            platform=host_platform(),
            arch=host_arch(),
            python=python_tag(),
            venv=str(venv_dir) if venv else "",
            set_vars=set_vars,
            prepend=prepend,
            packages=stores,
        )

        written: list[Path] = []
        if not dry_run:
            self.env_dir.mkdir(parents=True, exist_ok=True)
            written.append(self._write_descriptor(descriptor))
            written.extend(self._write_activators(descriptor))
        return descriptor, written

    def _make_venv(self, venv_dir: Path) -> None:
        """Create a real virtual environment (idempotent)."""
        if (venv_dir / "pyvenv.cfg").is_file():
            return
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [sys.executable, "-m", "venv", str(venv_dir)],
            check=True, capture_output=True, text=True, timeout=300,
        )

    def _write_descriptor(self, descriptor: EnvironmentDescriptor) -> Path:
        path = self.env_dir / DESCRIPTOR_NAME
        path.write_text(json.dumps(descriptor.to_dict(), indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
        return path

    def _write_activators(self, descriptor: EnvironmentDescriptor) -> list[Path]:
        d = descriptor.to_dict()
        out: list[Path] = []

        ps1 = self.env_dir / "activate.ps1"
        ps1.write_text(_render_powershell(d), encoding="utf-8")
        out.append(ps1)

        sh = self.env_dir / "activate.sh"
        sh.write_text(_render_posix(d), encoding="utf-8")
        out.append(sh)

        cmd = self.env_dir / "activate.cmd"
        cmd.write_text(_render_cmd(d), encoding="utf-8")
        out.append(cmd)

        return out

    # --- introspection -----------------------------------------------------
    def load_descriptor(self) -> dict[str, Any] | None:
        path = self.env_dir / DESCRIPTOR_NAME
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def clean(self) -> bool:
        import shutil
        if self.env_dir.is_dir():
            shutil.rmtree(self.env_dir, ignore_errors=True)
            return True
        return False


def _ps_escape(s: str) -> str:
    """Return a PowerShell single-quoted literal (no $ expansion possible)."""
    return "'" + str(s).replace("'", "''") + "'"


def _cmd_escape(s: str) -> str:
    """Escape a value for a double-quoted cmd.exe `set` statement."""
    return (str(s).replace("^", "^^").replace('"', '""')
            .replace("%", "%%").replace("&", "^&").replace("|", "^|"))


def _render_powershell(d: dict[str, Any]) -> str:
    lines = [
        "# Generated by novium-upm - activate the isolated NuPM environment.",
        "#   . .\\.novium\\env\\activate.ps1",
    ]
    for key, val in (d.get("set", {}) or {}).items():
        lines.append(f'$env:{key} = {_ps_escape(val)}')
    for key, parts in (d.get("prepend", {}) or {}).items():
        clean = [str(p) for p in parts if p]
        if not clean:
            continue
        joined = ";".join(clean)
        lines.append(f'$env:{key} = {_ps_escape(joined)} + '
                     f'(if ($env:{key}) {{ ";" + $env:{key} }} else {{ "" }})')
    message = (f"nupm: environment active for {d.get('project', '')} "
               f"({d.get('platform', '')})")
    lines.append(f'Write-Host {_ps_escape(message)}')
    return "\n".join(lines) + "\n"


def _sh_escape(s: str) -> str:
    return "'" + str(s).replace("'", "'\\''") + "'"


def _render_posix(d: dict[str, Any]) -> str:
    lines = [
        "#!/bin/sh",
        "# Generated by novium-upm - activate the isolated NuPM environment.",
        "#   . ./.novium/env/activate.sh",
    ]
    for key, val in (d.get("set", {}) or {}).items():
        lines.append(f"export {key}={_sh_escape(val)}")
    for key, parts in (d.get("prepend", {}) or {}).items():
        clean = [str(p) for p in parts if p]
        if not clean:
            continue
        joined = ":".join(_sh_escape(p) for p in clean)
        lines.append(f'export {key}="{joined}${{' + key + ':+:$' + key + '}"')
    message = (f"nupm: environment active for {d.get('project', '')} "
               f"({d.get('platform', '')})")
    lines.append(f"echo {_sh_escape(message)}")
    return "\n".join(lines) + "\n"


def _render_cmd(d: dict[str, Any]) -> str:
    lines = [
        "@echo off",
        "REM Generated by novium-upm - activate the isolated NuPM environment.",
        "REM   .novium\\env\\activate.cmd",
    ]
    for key, val in (d.get("set", {}) or {}).items():
        lines.append(f'set "{key}={_cmd_escape(val)}"')
    for key, parts in (d.get("prepend", {}) or {}).items():
        clean = [str(p) for p in parts if p]
        if not clean:
            continue
        joined = ";".join(_cmd_escape(p) for p in clean)
        lines.append(f'set "{key}={joined};%{key}%"')
    lines.append("echo nupm: environment active")
    return "\r\n".join(lines) + "\r\n"
