"""Shared progress-line rendering (bar, percent, ETA, self-cycling jokes).

Kept dependency-free so both the Python CLI and the PowerShell bootstrapper
can render the same kind of line.  The installer duplicates the (short) joke
list in PowerShell; this module is the Python side of that contract.
"""
from __future__ import annotations

import sys
import threading
import time

#: Short lines that fit next to a progress bar without wrapping.
JOKES: tuple[str, ...] = (
    "It's not stuck, it's thoughtfully paced.",
    "Reticulating splines...",
    "Downloading all of the internet (one package at a time).",
    "Dependency hell called. It wants its circle back.",
    "Have you tried turning it off and on again?",
    "The package is fine. You are the bug.",
    "npm install --save-procrastination",
    "It works on my machine. Your machine is clearly jealous.",
    "404: Common sense not found.",
    "There is no place like 127.0.0.1.",
    "I would tell you a UDP joke, but you might not get it.",
    "Your cache has seen things.",
    "The resolver considered 10,000 versions and chose chaos.",
    "It's not technical debt if you call it legacy architecture.",
    "This fine package was brought to you by the letter F and the number 404.",
    "The compiler is never wrong; it is merely explaining the problem.",
    "Your build is like a fine wine: it needs time.",
    "We tested in production. Thoroughly.",
    "I ran it locally and it worked. Then I woke up.",
    "The lockfile is the only stable relationship in this repo.",
)


def bar(pct: float, width: int = 20) -> str:
    """Return an ASCII progress bar such as ``[####------]``."""
    filled = max(0, min(width, int(width * max(0.0, min(100.0, pct)) / 100)))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def joke_at(index: int) -> str:
    """Deterministic joke for ``index`` (cycles forever)."""
    return JOKES[index % len(JOKES)]


def render(label: str, done: int, total: int | None, elapsed: float,
           joke_index: int = -1, width: int = 20) -> str:
    """Render one ``\\r``-prefixed progress line.

    ``joke_index`` is the index of the joke to show; pass ``-1`` to omit it.
    Callers keep their own counter and increment it on each rendered update so
    the joke cycles instead of freezing while a long download is in flight.
    """
    if total and total > 0:
        pct = min(100.0, done / total * 100)
        rate = done / max(0.001, elapsed)
        eta = max(0.0, total - done) / rate if rate > 0 else 0.0
        core = (f"\r  {label}: {bar(pct, width)} {pct:5.1f}% "
                f"({done}/{total}, ~{eta:.0f}s left)")
    else:
        core = f"\r  {label}: {done} ({elapsed:.1f}s elapsed)"
    if joke_index >= 0:
        core += "  " + joke_at(joke_index)
    # Fixed width, mirroring install.ps1's Write-InstallProgress: every
    # redraw fully covers the previous line, so a shorter joke can never
    # leave the tail of a longer one visible ("overlayed" jokes).
    return core.ljust(140)[:140]


class LiveProgress:
    """Heartbeat progress line for one long, indivisible operation.

    A single slow compile or stalled download updates no callback, which makes
    even a healthy process look hung. This thread reprints the current state
    with a *different* joke every ``interval`` seconds until :meth:`finish`.

    Use it as a context manager so the thread always stops, even on errors::

        with LiveProgress("install", 3) as progress:
            progress.set(1)
            do_slow_work()
    """

    def __init__(self, label: str, total: int, *, interval: float = 2.0,
                 enabled: bool = True, stream=None) -> None:
        self.label = label
        self.total = total
        self.interval = interval
        self.enabled = enabled
        self.stream = stream if stream is not None else sys.stderr
        self._done = 0
        self._joke_index = 0
        self._started = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set(self, done: int) -> None:
        self._done = int(done)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            done = self._done
            index = self._joke_index
            self._joke_index += 1
            try:
                self.stream.write(render(self.label, done, self.total,
                                         time.monotonic() - self._started,
                                         joke_index=index))
                self.stream.flush()
            except (OSError, ValueError):
                return

    def start(self) -> LiveProgress:
        if self.enabled and self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name=f"nupm-progress-{self.label}")
            self._thread.start()
        return self

    def finish(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self.enabled:
            try:
                self.stream.write("\n")
                self.stream.flush()
            except (OSError, ValueError):
                pass

    def __enter__(self) -> LiveProgress:
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.finish()


__all__ = ["JOKES", "LiveProgress", "bar", "joke_at", "render"]
