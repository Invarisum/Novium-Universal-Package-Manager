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

from . import progress, theme

_DEFAULTS = {"quiet": False, "json": False, "yes": False,
             "non_interactive": False, "verbose": False, "explain": False}
_state: dict[str, bool] = dict(_DEFAULTS)
_depth = 0

#: ANSI palette reused from ``nupm.shell.render_prompt`` so the CLI stays
#: dependency-free on a fresh PC. NO_COLOR (any value) always wins, matching
#: the existing shell-prompt convention.
_CODES = {"reset": "0", "bold": "1", "dim": "2", "red": "31",
          "green": "32", "yellow": "33", "blue": "34", "cyan": "36"}


_vt_ready: bool | None = None


def _windows_vt_ready(*, enable: bool = False) -> bool:
    """Check whether the Windows console already renders ANSI escapes.

    Do not switch VT processing on by default: some Windows PowerShell 5.1
    conhost sessions accept the mode change but still print the escape bytes
    literally. Only an explicitly FORCE_COLOR request tries to enable it.
    """
    global _vt_ready
    if sys.platform != "win32":
        return True
    if not enable and _vt_ready is not None:
        return _vt_ready
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        enable_vt = 0x0004
        # Both streams must render escapes: theme output is split between
        # stdout (headers/panels) and stderr (errors). Enabling only one left
        # raw \\x1b[31m bytes on the other.
        ready = True
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                ready = False
                continue
            if enable and not mode.value & enable_vt:
                kernel32.SetConsoleMode(handle, mode.value | enable_vt)
                kernel32.GetConsoleMode(handle, ctypes.byref(mode))
            if not mode.value & enable_vt:
                ready = False
        if ready:
            _vt_ready = True
            return True
    except Exception:
        pass
    if not enable:
        _vt_ready = False
    return False


def color_enabled() -> bool:
    """Whether styled terminal output is appropriate right now."""
    if flag("json"):
        return False
    # argparse errors happen before ux.session() is entered; honour --json
    # there too so machine-readable runs never contain ANSI escapes.
    if not in_session() and "--json" in sys.argv[1:]:
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    force = os.environ.get("FORCE_COLOR", "").strip().lower()
    if force not in ("", "0", "false", "no"):
        _windows_vt_ready(enable=True)  # explicit request; best effort
        return True
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    if os.environ.get("NOVIUM_IN_DAEMON") and \
            os.environ.get("NOVIUM_DAEMON_STDERR_TTY") == "1":
        # The daemon's own stderr is a capture stream with no console
        # handle to enable VT on; the client (whose terminal this output
        # reaches) reported a TTY, so colour is appropriate.
        return True
    if not _windows_vt_ready(enable=True):
        return False
    stream = sys.stderr
    return bool(getattr(stream, "isatty", lambda: False)())


def paint(text: object, *styles: str) -> str:
    """Wrap ``text`` in ANSI styles when color is enabled."""
    value = str(text)
    if not value or not color_enabled():
        return value
    prefix = "".join(f"\033[{_CODES[style]}m" for style in styles if style in _CODES)
    return f"{prefix}{value}\033[0m" if prefix else value


def red(text: object) -> str:
    return paint(text, "red")


def green(text: object) -> str:
    return paint(text, "green")


def yellow(text: object) -> str:
    return paint(text, "yellow")


def cyan(text: object) -> str:
    return paint(text, "cyan")


def bold(text: object) -> str:
    return paint(text, "bold")


def mark(text: str, token: str, *styles: str) -> str:
    """Highlight the first case-sensitive occurrence of ``token`` in ``text``.

    Without color the original string is returned byte-for-byte, so existing
    substring assertions in scripts and tests keep working.
    """
    if not token or token not in text or not color_enabled():
        return text
    before, after = text.split(token, 1)
    return before + paint(token, *styles) + after


def error(message: object, *, hint: str = "", code: str = "") -> str:
    """Print a styled one-line error to stderr and return the plain text.

    The ``nupm: error: <message>`` substring is kept contiguous at all times.
    When ``code`` (an ``X-XX`` catalog code) is given, a structured block is
    appended: the code, a one-line inspection of what is wrong, and a link
    to the code's entry in the repository's ``docs/error_codes.md``.
    """
    plain = f"nupm: error: {message}"
    print(f"{theme.paint(theme.g().cross, 'red')} {red(plain)}", file=sys.stderr, flush=True)
    if hint:
        print(f"  {cyan('Try:')} {hint}", file=sys.stderr, flush=True)
    if code:
        from .errors import format_error

        print(format_error(code, str(message)), file=sys.stderr, flush=True)
    return plain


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
        print(message, flush=True)


def detail(message: str) -> None:
    """Print extra context with --verbose or --explain."""
    if (flag("verbose") or flag("explain")) and not flag("quiet"):
        print(message, flush=True)


def hint(message: str) -> None:
    """Print an actionable next step ('Try: ...') when not quiet."""
    if not flag("quiet"):
        print(f"Try: {message}", flush=True)


def warn(message: str) -> None:
    """Print a gentle warning to stderr unless quiet."""
    if not flag("quiet"):
        print(f"nupm: heads up: {message}", file=sys.stderr, flush=True)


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
                 min_bytes: int = 1 << 20, jokes: bool = True):
        self.label = label
        self.interval = interval
        self.min_bytes = min_bytes  # don't print a progress line for tiny files
        self.jokes = jokes
        self._lock = threading.Lock()
        self._last = float("-inf")  # always emit the first update
        self._start = time.monotonic()
        self._done = 0
        self._total: int | None = None
        self._suppressed = False
        self._joke_index = 0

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
            joke_index = self._joke_index if self.jokes else -1
            self._joke_index += 1
        elapsed = max(0.001, now - self._start)
        # Keep a human-readable byte count next to the percentage while the
        # shared renderer supplies the bar, ETA and a joke that cycles on every
        # update — a long install no longer looks frozen.
        message = progress.render(self.label, done, total_value, elapsed,
                                  joke_index=joke_index)
        if total_value:
            message = message.replace(
                f"({done}/{total_value},",
                f"({human_bytes(done)}/{human_bytes(total_value)},", 1)
        sys.stderr.write(message)
        sys.stderr.flush()

    def finish(self) -> None:
        if flag("quiet") or flag("json") or self._suppressed:
            return
        with self._lock:
            done, total_value = self._done, self._total
        elapsed = duration(time.monotonic() - self._start)
        # Pad to the same fixed 140-column width as progress.render so the
        # final line fully covers the last joke-bearing redraw.
        if total_value:
            line = (f"\r  {self.label}: {human_bytes(done)}/{human_bytes(total_value)} "
                    f"in {elapsed}")
        else:
            line = f"\r  {self.label}: {human_bytes(done)} in {elapsed}"
        sys.stderr.write(line.ljust(140) + "\n")
        sys.stderr.flush()


__all__ = ["Progress", "bold", "color_enabled", "confirm", "cyan", "detail",
           "duration", "error", "flag", "green", "hint", "human_bytes",
           "in_session", "mark", "note", "paint", "red", "seconds", "session",
           "warn", "yellow"]
