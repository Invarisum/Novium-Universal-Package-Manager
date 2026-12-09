"""Cross-platform advisory file locking for safe concurrent writes.

Used to serialize mutations of the global package cache and registry index so
two concurrent ``nupm`` processes cannot interleave a ``rmtree`` + extract and
corrupt each other's entries.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import IO, Literal

if os.name == "nt":  # pragma: no cover - platform specific
    import msvcrt
else:  # pragma: no cover - platform specific
    import fcntl


class FileLock:
    """Advisory exclusive lock backed by the OS (``msvcrt`` / ``flock``).

    Re-entrant only within one handle; intended for short critical sections::

        with FileLock(path):
            ...
    """

    def __init__(self, path: Path | str, timeout: float = 30.0, poll: float = 0.05):
        self.path = Path(path)
        self.timeout = timeout
        self.poll = poll
        self._fh: IO[str] | None = None

    def _lock(self) -> None:
        assert self._fh is not None
        if os.name == "nt":
            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        else:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]

    def _unlock(self) -> None:
        assert self._fh is not None
        if os.name == "nt":
            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
        else:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)  # type: ignore[attr-defined]

    def acquire(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+")  # noqa: SIM115 - handle kept open for the lock's lifetime
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._lock()
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    self._fh.close()
                    self._fh = None
                    raise TimeoutError(
                        f"could not acquire lock {self.path} within {self.timeout}s") from None
                time.sleep(self.poll)

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            self._unlock()
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> FileLock:
        return self.acquire()

    def __exit__(self, *exc: object) -> Literal[False]:
        self.release()
        return False
