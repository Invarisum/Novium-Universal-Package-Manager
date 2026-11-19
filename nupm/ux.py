"""Calm, predictable CLI experience: global flags, prompts and hints.

The state is scoped to the outermost ``nupm.cli.main`` call so nested in-process
dispatches (family CLI, runner) inherit the same settings without leaking them
into the next top-level invocation.
"""
from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

_DEFAULTS = {"quiet": False, "json": False, "yes": False,
             "non_interactive": False, "verbose": False, "explain": False}
_state: dict[str, bool] = dict(_DEFAULTS)
_depth = 0


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _configure(ns: Any) -> None:
    agent = _env_flag("NOVIUM_AGENT")
    _state.update({
        "quiet": bool(getattr(ns, "quiet", False)) or agent or _env_flag("NOVIUM_QUIET"),
        "json": bool(getattr(ns, "global_json", False)) or _env_flag("NOVIUM_JSON"),
        "yes": bool(getattr(ns, "global_yes", False)) or _env_flag("NOVIUM_YES"),
        "non_interactive": (bool(getattr(ns, "non_interactive", False)) or agent
                            or not sys.stdin.isatty()
                            or _env_flag("NOVIUM_NON_INTERACTIVE")),
        "verbose": bool(getattr(ns, "verbose", False)) or _env_flag("NOVIUM_VERBOSE"),
        "explain": bool(getattr(ns, "explain", False)) or _env_flag("NOVIUM_EXPLAIN"),
    })


@contextlib.contextmanager
def session(ns: Any | None = None) -> Iterator[None]:
    """Scope UX flags to one top-level CLI invocation."""
    global _depth
    outermost = _depth == 0
    _depth += 1
    if outermost:
        _configure(ns)
    try:
        yield
    finally:
        _depth -= 1
        if _depth == 0:
            _state.update(_DEFAULTS)


def flag(name: str) -> bool:
    return bool(_state.get(name, False))


def in_session() -> bool:
    """True while a top-level CLI invocation is active."""
    return _depth > 0


def note(message: str) -> None:
    """Print a friendly status line unless the user asked for quiet output."""
    if not flag("quiet"):
        print(message)


def detail(message: str) -> None:
    """Print extra context with --verbose or --explain."""
    if (flag("verbose") or flag("explain")) and not flag("quiet"):
        print(message)


def hint(message: str) -> None:
    """Print an actionable next step ('Try: ...') when not quiet."""
    if not flag("quiet"):
        print(f"Try: {message}")


def warn(message: str) -> None:
    """Print a gentle warning to stderr unless quiet."""
    if not flag("quiet"):
        print(f"nupm: heads up: {message}", file=sys.stderr)


def confirm(prompt: str, *, default: bool = False) -> bool:
    """Ask a confirmation question with predictable non-interactive behavior.

    ``--yes`` accepts; ``--non-interactive``/no TTY decline safely and print the
    exact flag to re-run with. No prompt ever hangs an agent.
    """
    if flag("yes"):
        return True
    if flag("non_interactive"):
        if not flag("quiet"):
            print(f"nupm: non-interactive; declining ({prompt})", file=sys.stderr)
            print("Try: re-run with --yes to apply", file=sys.stderr)
        return default
    try:
        answer = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    except EOFError:
        print()
        return default
    if not answer:
        return default
    return answer in ("y", "yes")


def duration(value: float) -> str:
    """Format a number of seconds."""
    elapsed = max(0.0, float(value))
    if elapsed < 60:
        return f"{elapsed:.1f}s"
    return f"{int(elapsed // 60)}m {elapsed % 60:.0f}s"


def seconds(started: float) -> str:
    """Human-readable elapsed time from a ``time.monotonic()`` start value."""
    return duration(time.monotonic() - started)


def human_bytes(count: int | float) -> str:
    value = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}TB"


class Progress:
    """Throttled, thread-safe download progress line with a real ETA.

    The downloader reports ``(chunk_bytes, total_bytes_or_None)``. When a total
    is known we show percent and an estimated time remaining derived from the
    recent transfer rate; otherwise we show bytes transferred.
    """

    def __init__(self, label: str, *, interval: float = 0.1,
                 min_bytes: int = 1 << 20):
        self.label = label
        self.interval = interval
        self.min_bytes = min_bytes  # don't print a progress line for tiny files
        self._lock = threading.Lock()
        self._last = float("-inf")  # always emit the first update
        self._start = time.monotonic()
        self._done = 0
        self._total: int | None = None
        self._suppressed = False

    def __call__(self, chunk: int, total: int | None) -> None:
        if flag("quiet") or flag("json"):
            return
        now = time.monotonic()
        with self._lock:
            self._done += int(chunk)
            if total is not None:
                self._total = int(total)
                if total < self.min_bytes:
                    self._suppressed = True
            if self._suppressed or (now - self._last < self.interval
                                    and self._done != self._total):
                return
            self._last = now
            done, total_value = self._done, self._total
        elapsed = max(0.001, now - self._start)
        rate = done / elapsed
        if total_value and rate > 0:
            pct = min(100.0, done / total_value * 100)
            remaining = max(0, total_value - done)
            eta = remaining / rate
            message = (f"\r  {self.label}: {pct:5.1f}% "
                       f"({human_bytes(done)}/{human_bytes(total_value)}, "
                       f"~{duration(eta)} left)")
        else:
            message = f"\r  {self.label}: {human_bytes(done)} ({duration(elapsed)} elapsed)"
        sys.stderr.write(message)
        sys.stderr.flush()

    def finish(self) -> None:
        if flag("quiet") or flag("json") or self._suppressed:
            return
        with self._lock:
            done, total_value = self._done, self._total
        elapsed = duration(time.monotonic() - self._start)
        if total_value:
            sys.stderr.write(
                f"\r  {self.label}: {human_bytes(done)}/{human_bytes(total_value)} "
                f"in {elapsed}          \n")
        else:
            sys.stderr.write(f"\r  {self.label}: {human_bytes(done)} in {elapsed}          \n")
        sys.stderr.flush()


__all__ = ["Progress", "confirm", "detail", "duration", "flag", "hint",
           "human_bytes", "in_session", "note", "seconds", "session", "warn"]
