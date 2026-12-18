"""Configurable trust gate for tasks declared in manifests or auto-detection.

NUPM can discover build/run/test/lint commands in a project, but executing them
should require an explicit decision the first time a command is seen. This
module keeps that decision in ``<project>/.novium/task-trust.json`` so it
survives later invocations:

    {"version": 1, "allow": [{"hash": "...", "command": "...",
                              "approved_at": "..."}], "deny": [...],
     "policy": "ask"}

Policies:
    ``always``  run every task, remember nothing
    ``never``   refuse every task
    ``ask``     prompt on first use, then remember allow/deny by command hash

Design notes: the gate never shells out (no ``shell=True`` anywhere here),
hashes are computed over the whitespace-normalized command, all writes are
atomic and confined to the project's ``.novium`` directory, and user-facing
messages truncate the command so secrets embedded in it cannot be logged in
full.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

#: Valid policy modes, also used to sanitize values read from disk/config/env.
MODES = ("ask", "always", "never")
TRUST_NAME = "task-trust.json"
NOVIUM_DIR = ".novium"
ENV_POLICY = "NOVIUM_TASK_POLICY"
CONFIG_KEY = "task_policy"
DISPLAY_LIMIT = 120


class TaskDenied(RuntimeError):
    """Raised when the configured policy forbids execution of a task."""


def _clean_mode(value: Any) -> str | None:
    """Return a normalized policy mode, or ``None`` when value is unusable."""
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    return candidate if candidate in MODES else None


def _display(command: str) -> str:
    """Truncate a command for prompts and errors so secrets are not echoed."""
    return str(command)[:DISPLAY_LIMIT]


def command_hash(command: str) -> str:
    """SHA-256 of the command after stripping surrounding whitespace.

    Internal whitespace is preserved exactly, so ``"a  b"`` and ``"a b"`` are
    distinct commands while ``" a b "`` and ``"a b"`` are the same command.
    """
    normalized = str(command).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def trust_file(project_dir: Path) -> Path:
    """Path of the trust store for ``project_dir``."""
    return Path(project_dir) / NOVIUM_DIR / TRUST_NAME


def _normalize(data: Any) -> dict[str, Any]:
    """Repair a decoded trust mapping into the canonical schema."""
    result: dict[str, Any] = dict(data) if isinstance(data, dict) else {}
    version = result.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        version = 1
    result["version"] = version
    for key in ("allow", "deny"):
        entries = result.get(key)
        if not isinstance(entries, list):
            entries = []
        repaired: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            digest = item.get("hash")
            if not isinstance(digest, str) or not digest:
                continue  # an entry without a hash can never match a command
            if not isinstance(item.get("command"), str):
                item["command"] = ""
            repaired.append(item)
        result[key] = repaired
    result["policy"] = _clean_mode(result.get("policy")) or "ask"
    return result


def load_trust(project_dir: Path) -> dict[str, Any]:
    """Load the trust store, tolerating a missing or corrupt file.

    Bad JSON, non-mapping roots and malformed entries never propagate: a fresh
    schema with empty allow/deny lists and the default ``ask`` policy is
    returned instead. Loading never creates or rewrites the file.
    """
    path = trust_file(project_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raw = {}
    return _normalize(raw)


def save_trust(project_dir: Path, data: dict) -> None:
    """Atomically write ``data`` to the project trust file.

    A temporary file is created in the same ``.novium`` directory and then
    swapped into place with :func:`os.replace`, so readers never observe a
    partially written trust store. All filesystem activity stays under the
    project's ``.novium`` directory.
    """
    path = trust_file(project_dir)
    from .filelog import snapshot

    snapshot(path, command="tasktrust.save")
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(_normalize(data), indent=2, sort_keys=True) + "\n"
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=".task-trust-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name is not None:
            # The temp file is gone after a successful replace; cleanup only
            # matters on failure and must never mask the original exception.
            with suppress(FileNotFoundError):
                os.unlink(temp_name)


def policy_for(project_dir: Path, config: dict | None = None,
               env: dict | None = None) -> str:
    """Resolve the active policy: environment > config > trust file > default.

    ``env`` defaults to :data:`os.environ`; pass a plain dict in tests. Invalid
    values at any level are ignored so a typo cannot silently mean ``always``.
    The default is ``ask``.
    """
    env_map: Any = os.environ if env is None else env
    cfg = config or {}
    for raw in (env_map.get(ENV_POLICY), cfg.get(CONFIG_KEY)):
        mode = _clean_mode(raw)
        if mode is not None:
            return mode
    with suppress(Exception):
        mode = _clean_mode(load_trust(project_dir).get("policy"))
        if mode is not None:
            return mode
    return "ask"


def _record(project_dir: Path, command: str, decision: str) -> None:
    """Add ``command`` to one list and remove it from the opposing list."""
    digest = command_hash(command)
    other = "deny" if decision == "allow" else "allow"
    data = load_trust(project_dir)
    data[other] = [e for e in data[other] if e.get("hash") != digest]
    if not any(e.get("hash") == digest for e in data[decision]):
        entry: dict[str, Any] = {"hash": digest, "command": str(command)}
        if decision == "allow":
            entry["approved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        data[decision].append(entry)
    save_trust(project_dir, data)


def allow_command(project_dir: Path, command: str) -> None:
    """Explicitly allow a command, remembering the decision on disk."""
    _record(project_dir, command, "allow")


def deny_command(project_dir: Path, command: str) -> None:
    """Explicitly deny a command, remembering the decision on disk."""
    _record(project_dir, command, "deny")


def list_trusted(project_dir: Path) -> list[dict]:
    """Return copies of the currently allowed command entries."""
    return [dict(entry) for entry in load_trust(project_dir)["allow"]]


def clear_trust(project_dir: Path) -> None:
    """Forget every remembered decision (policy falls back to ``ask``)."""
    save_trust(project_dir, {"version": 1, "allow": [], "deny": [], "policy": "ask"})


def _stdin_is_tty() -> bool:
    """Best-effort TTY probe; unknown or broken stdin means not interactive."""
    try:
        stream = sys.stdin
        return bool(stream is not None and stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _matched(entries: list[dict], digest: str) -> bool:
    return any(entry.get("hash") == digest for entry in entries)


def check_task(command: str, project_dir: Path, *, config: dict | None = None,
               env: dict | None = None, assume_yes: bool = False,
               non_interactive: bool = False,
               explainer: Callable[[str], Any] | None = None) -> bool:
    """Gate execution of ``command`` according to the configured policy.

    Returns ``True`` when the task may run. Raises :class:`TaskDenied` when the
    policy forbids it, including the first-use prompt being declined or there
    being no interactive terminal to answer it.
    """
    command = str(command)
    mode = policy_for(project_dir, config=config, env=env)
    if mode == "always":
        return True
    if mode == "never":
        raise TaskDenied(
            f"nupm: task execution blocked by policy 'never': {_display(command)}")

    digest = command_hash(command)
    data = load_trust(project_dir)
    if _matched(data["allow"], digest):
        return True
    if _matched(data["deny"], digest):
        raise TaskDenied(f"nupm: task previously denied: {_display(command)}")

    if assume_yes:
        allow_command(project_dir, command)
        return True
    if non_interactive or not _stdin_is_tty():
        raise TaskDenied(
            "nupm: task requires approval; pass --yes or set "
            f"NOVIUM_TASK_POLICY=always to run it: {_display(command)}")

    if explainer is not None and callable(explainer):
        with suppress(Exception):
            explainer(command)

    try:
        answer = input(f"nupm: run declared task? [y/N] {_display(command)}: ")
    except (EOFError, KeyboardInterrupt):
        deny_command(project_dir, command)
        raise TaskDenied(
            f"nupm: task denied (no answer): {_display(command)}") from None

    if str(answer).strip().lower() in ("y", "yes"):
        allow_command(project_dir, command)
        return True
    deny_command(project_dir, command)
    raise TaskDenied(f"nupm: task denied by user: {_display(command)}")


__all__ = [
    "DISPLAY_LIMIT",
    "ENV_POLICY",
    "MODES",
    "TaskDenied",
    "allow_command",
    "check_task",
    "clear_trust",
    "command_hash",
    "deny_command",
    "list_trusted",
    "load_trust",
    "policy_for",
    "save_trust",
    "trust_file",
]
