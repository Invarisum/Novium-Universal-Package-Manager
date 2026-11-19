"""Unified facade over external package managers (pip, uv, cargo, go, apt).

NUPM keeps its *own* registry separate: this module never registers or resolves
NUPM packages.  It only builds and runs commands for external package managers
so callers can install/remove/list/search through a single, predictable API.

Design rules (security relevant):

* Every command is an **argv list** built from trusted, static templates plus
  opaque user-supplied package strings.  ``shell=True`` and ``eval`` are never
  used, so shell metacharacters in a package name are passed literally.
* ``apt`` is privileged: it refuses to build an install/remove command unless
  ``yes=True`` is passed explicitly (no silent automation).
* Every real invocation goes through :func:`subprocess.run` with an explicit
  ``timeout`` and captured output, which is capped before being returned.
"""
from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import guard

#: Token inside an args template that is expanded with the package list.
_PACKAGES = "{packages}"

#: Cap on captured stdout/stderr (64 KiB per stream).
MAX_OUTPUT_BYTES = 64 * 1024

#: Conventional exit status reported when a child process times out.
TIMEOUT_RETURNCODE = 124

_SUMMARY_DETAIL_LEN = 160


class BackendError(RuntimeError):
    """Raised for unsupported operations or missing explicit confirmation."""


@dataclass(frozen=True)
class BackendSpec:
    """Declarative description of one external package manager."""

    name: str
    exe: str
    install_args_template: tuple[str, ...]
    remove_args_template: tuple[str, ...]
    list_args: tuple[str, ...]
    search_args: tuple[str, ...]
    needs_sudo: bool = False
    description: str = ""


#: The supported backends.  An empty remove/search template means the backend
#: does not support that action (e.g. ``go`` has no uninstall / index search).
BACKENDS: dict[str, BackendSpec] = {
    "pip": BackendSpec(
        name="pip",
        exe="pip",
        install_args_template=("install", _PACKAGES),
        remove_args_template=("uninstall", "-y", _PACKAGES),
        list_args=("list",),
        search_args=("index",),
        description="Python packages from PyPI via pip",
    ),
    "uv": BackendSpec(
        name="uv",
        exe="uv",
        install_args_template=("pip", "install", _PACKAGES),
        remove_args_template=("pip", "uninstall", _PACKAGES),
        list_args=("pip", "list"),
        search_args=("pip", "index"),
        description="Fast Python package manager (uv pip)",
    ),
    "cargo": BackendSpec(
        name="cargo",
        exe="cargo",
        install_args_template=("install", _PACKAGES),
        remove_args_template=("uninstall", _PACKAGES),
        list_args=("install", "--list"),
        search_args=("search",),
        description="Rust crates via Cargo",
    ),
    "go": BackendSpec(
        name="go",
        exe="go",
        install_args_template=("install", _PACKAGES),
        remove_args_template=(),  # `go` has no uninstall command
        list_args=("list", "-m", "all"),
        search_args=(),  # `go` has no package index search command
        description="Go modules via the go tool (no uninstall/search)",
    ),
    "apt": BackendSpec(
        name="apt",
        exe="apt-get",
        install_args_template=("install", "-y", _PACKAGES),
        remove_args_template=("remove", "-y", _PACKAGES),
        list_args=("list", "--installed"),
        search_args=("search",),
        needs_sudo=True,
        description="Debian/Ubuntu system packages (requires explicit yes=True)",
    ),
}


@dataclass
class BackendResult:
    """Outcome of :func:`run_backend` (or a dry-run plan)."""

    backend: str
    action: str
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    ok: bool


def _get_spec(backend: str | BackendSpec) -> BackendSpec:
    if isinstance(backend, BackendSpec):
        return backend
    try:
        return BACKENDS[str(backend).strip().lower()]
    except (KeyError, AttributeError):
        raise BackendError(f"unknown backend: {backend!r}") from None


def _as_packages(value: str | Iterable[Any] | None) -> list[str]:
    """Normalize an install/remove argument into a list of package strings."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [str(value)]


def _as_query(value: str | Iterable[Any] | None) -> str:
    """Normalize a search argument into a single query token."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(str(item) for item in value)
    return str(value)


def detect_backends() -> dict[str, str]:
    """Return ``{backend_name: executable_path}`` for backends found on PATH.

    Unavailable backends are simply omitted.  ``shutil.which`` is the only
    probe; no external process is executed.
    """
    found: dict[str, str] = {}
    for name, spec in BACKENDS.items():
        path = shutil.which(spec.exe)
        if path:
            found[name] = path
    return found


def build_command(
    backend: str | BackendSpec,
    action: str,
    packages_or_query: str | Iterable[Any] | None,
    *,
    yes: bool = False,
) -> list[str]:
    """Build an argv list for ``action``; never a shell string.

    ``action`` is one of ``install``, ``remove``, ``list``, ``search``.
    Unsupported operations and unconfirmed privileged operations raise
    :class:`BackendError` instead of producing a command.
    """
    spec = _get_spec(backend)
    action = str(action).strip().lower()

    if action in ("install", "remove"):
        template = (spec.install_args_template if action == "install"
                    else spec.remove_args_template)
        if not template:
            raise BackendError(
                f"backend '{spec.name}' does not support '{action}'")
        if spec.needs_sudo and not yes:
            raise BackendError(
                f"backend '{spec.name}' confirmation required "
                f"for '{action}' (pass yes=True)")
        argv = [spec.exe]
        for token in template:
            if token == _PACKAGES:
                argv.extend(_as_packages(packages_or_query))
            else:
                argv.append(token)
        return argv

    if action == "list":
        return [spec.exe, *spec.list_args]

    if action == "search":
        if not spec.search_args:
            raise BackendError(
                f"backend '{spec.name}' does not support 'search'")
        argv = [spec.exe, *spec.search_args]
        query = _as_query(packages_or_query)
        if query:
            argv.append(query)
        return argv

    raise BackendError(f"unsupported action: {action!r}")


def _truncate(text: Any) -> str:
    """Coerce subprocess output to text and cap it at :data:`MAX_OUTPUT_BYTES`."""
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    value = str(text)
    if len(value) > MAX_OUTPUT_BYTES:
        return value[:MAX_OUTPUT_BYTES] + "\n... [output truncated]"
    return value


def run_backend(
    backend: str | BackendSpec,
    action: str,
    packages_or_query: str | Iterable[Any] | None,
    *,
    project_dir: Path | str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    timeout: float = 300,
    env: dict[str, str] | None = None,
) -> BackendResult:
    """Execute (or just plan) an external package-manager command.

    A dry run performs no subprocess call and returns a successful result whose
    ``argv`` is the exact command that would have run.  Real runs always pass a
    ``timeout`` and capture/cap both output streams.  Failures are reported as
    ``BackendResult(ok=False)`` rather than raised, except for command-building
    errors from :func:`build_command`.
    """
    spec = _get_spec(backend)
    argv = build_command(spec, action, packages_or_query, yes=yes)

    if dry_run:
        return BackendResult(spec.name, action, argv, 0, "", "", True)

    try:
        proc = subprocess.run(
            argv,
            cwd=project_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        return BackendResult(
            spec.name,
            action,
            argv,
            TIMEOUT_RETURNCODE,
            _truncate(exc.stdout),
            _truncate(exc.stderr) + f"\nbackend command timed out after {timeout}s",
            False,
        )
    except OSError as exc:
        return BackendResult(
            spec.name,
            action,
            argv,
            1,
            "",
            _truncate(str(exc)),
            False,
        )

    stdout = _truncate(getattr(proc, "stdout", "") or "")
    stderr = _truncate(getattr(proc, "stderr", "") or "")
    returncode = int(getattr(proc, "returncode", 1))
    return BackendResult(
        spec.name, action, argv, returncode, stdout, stderr,
        returncode == 0,
    )


def format_result(result: BackendResult) -> str:
    """Return a single-line, secret-redacted human summary of ``result``."""
    status = "ok" if result.ok else "failed"
    command = " ".join(str(part) for part in result.argv)
    detail = result.stdout or result.stderr or ""
    detail = " ".join(detail.split())  # collapse all whitespace onto one line
    if len(detail) > _SUMMARY_DETAIL_LEN:
        detail = detail[:_SUMMARY_DETAIL_LEN] + "..."
    parts = [
        f"{result.backend} {result.action}: {status}",
        f"rc={result.returncode}",
        f"$ {command}",
    ]
    if detail:
        parts.append(f"- {detail}")
    return guard.redact("  ".join(parts))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def record_backend_usage(
    backend: str | BackendSpec,
    action: str,
    packages: str | Iterable[Any] | None,
    project_dir: Path | str | None,
) -> None:
    """Best-effort append of a usage record to the global software ledger.

    Stored under ``ledger['backends'][name]`` are total call count, per-action
    counts, first/last timestamps and the packages/projects seen.  Any failure
    is swallowed: accounting must never break a package operation.
    """
    try:
        from . import software

        name = _get_spec(backend).name
        path = software.global_ledger_path()
        ledger = software.load_ledger(path)
        backends = ledger.get("backends")
        if not isinstance(backends, dict):
            backends = {}
            ledger["backends"] = backends

        entry = backends.get(name)
        if not isinstance(entry, dict):
            entry = {}
            backends[name] = entry

        now = _now_iso()
        try:
            entry["count"] = int(entry.get("count", 0)) + 1
        except (TypeError, ValueError):
            entry["count"] = 1
        entry["last_used"] = now
        entry.setdefault("first_used", now)

        actions = entry.get("actions")
        if not isinstance(actions, dict):
            actions = {}
            entry["actions"] = actions
        try:
            actions[action] = int(actions.get(action, 0)) + 1
        except (TypeError, ValueError):
            actions[action] = 1

        seen_packages = entry.setdefault("packages", [])
        if isinstance(seen_packages, list):
            for pkg in _as_packages(packages):
                if pkg not in seen_packages:
                    seen_packages.append(pkg)

        if project_dir is not None:
            projects = entry.setdefault("projects", [])
            if isinstance(projects, list):
                key = str(project_dir)
                if key not in projects:
                    projects.append(key)

        software.save_ledger(path, ledger)
    except Exception:
        # Ledger accounting is strictly best effort.
        pass


__all__ = [
    "BACKENDS",
    "MAX_OUTPUT_BYTES",
    "TIMEOUT_RETURNCODE",
    "BackendError",
    "BackendResult",
    "BackendSpec",
    "build_command",
    "detect_backends",
    "format_result",
    "record_backend_usage",
    "run_backend",
]
