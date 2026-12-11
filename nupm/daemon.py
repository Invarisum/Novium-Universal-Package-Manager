"""Persistent NUPM server so short commands don't pay Python startup cost.

A tiny native client (nupm-fast.exe) connects to this server, sends argv and
gets back stdout/stderr/exit code. The server keeps the CLI modules loaded.
"""
from __future__ import annotations

import contextlib
import io
import os
import secrets
import socket
import sys
import tempfile
from pathlib import Path
from typing import Any

MAGIC = b"NUPM"
SHUTDOWN = b"NUPX"  # 4-byte out-of-band stop signal
_stop_requested = False


def state_path() -> Path:
    override = os.environ.get("NOVIUM_DAEMON_FILE", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "novium-daemon.txt"


def spawn_detached(argv: list[str]) -> None:
    """Spawn ``argv`` as a fully detached background process.

    ``CREATE_BREAKAWAY_FROM_JOB`` matters for PyInstaller onefile builds:
    the bootloader places its child in a job object, and without breakaway
    the parent bootloader lingers ~15 s at exit waiting on the daemon
    grandchild. All stdio handles are DEVNULL so no pipe inherited from
    the caller can keep the parent waiting either.
    """
    import subprocess

    # Scrub PyInstaller env vars: a frozen child inherits _MEIPASS pointing
    # at its own extraction dir, which would make the daemon grandchild
    # reuse (and lock) that dir — the parent bootloader then spends ~15 s
    # retrying temp-dir deletion at exit. Without them the grandchild
    # extracts its own fresh temp dir and the parent exits immediately.
    env = {k: v for k, v in os.environ.items()
           if k != "_MEIPASS" and not k.startswith("_PYI_")}

    flags = 0
    if sys.platform == "win32":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000))
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True, env=env)
    except (OSError, subprocess.SubprocessError):
        if flags:
            # Job may not allow breakaway; retry with plain detached flags.
            plain = flags & ~getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB",
                                     0x01000000)
            subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=plain, close_fds=True, env=env)
        else:
            raise


def spawn_argv() -> list[str]:
    """Argv that starts a daemon process from the current interpreter.

    Frozen (PyInstaller) builds must go through the ``_internal_daemon``
    flag handled by ``cli.main`` because ``sys.executable`` is the nupm
    EXE itself, not a Python interpreter that could run ``daemon.py``.
    Source/checkout runs launch this file directly.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "_internal_daemon"]
    return [sys.executable, str(Path(__file__).resolve())]


def _read_exact(conn: socket.socket, size: int) -> bytes:
    chunks = []
    remaining = size
    while remaining:
        part = conn.recv(min(remaining, 65536))
        if not part:
            raise ConnectionError("daemon client disconnected")
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def handle(conn: socket.socket, token: str) -> None:
    global _stop_requested
    try:
        magic = _read_exact(conn, 4)
        if magic == SHUTDOWN:
            _stop_requested = True
            return
        if magic != MAGIC:
            return
        client_token = _read_exact(conn, int.from_bytes(
            _read_exact(conn, 4), "little")).decode("utf-8", "replace")
        if client_token != token:
            return
        argc = int.from_bytes(_read_exact(conn, 4), "little")
        argv: list[str] = []
        for _ in range(min(argc, 256)):
            size = int.from_bytes(_read_exact(conn, 4), "little")
            argv.append(_read_exact(conn, size).decode("utf-8", "replace"))
        # Acknowledge receipt immediately: the client uses a short timeout
        # waiting for this byte (a wedged/dead daemon must fail fast), then
        # switches to a long timeout for the actual response, which may
        # legitimately take seconds for first-call imports or installs.
        conn.sendall(b"K")
        from .cli import main

        # Commands executed *by* the daemon must never try to spawn another
        # daemon. cli.main() checks this flag before its best-effort start.
        os.environ["NOVIUM_IN_DAEMON"] = "1"
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = int(main(argv) or 0)
        except SystemExit as exc:
            code = int(exc.code or 0)
        except Exception as exc:  # never kill the daemon on one bad command
            err.write(f"nupm daemon error: {exc}\n")
            code = 1
        out_bytes = out.getvalue().encode("utf-8")
        err_bytes = err.getvalue().encode("utf-8")
        conn.sendall(code.to_bytes(4, "little", signed=True)
                     + len(out_bytes).to_bytes(4, "little") + out_bytes
                     + len(err_bytes).to_bytes(4, "little") + err_bytes)
    except Exception:
        # One bad/hung client (token mismatch, disconnect mid-request,
        # broken pipe writing the response) must never kill the daemon.
        pass
    finally:
        conn.close()


def serve(*, host: str = "127.0.0.1", port: int = 0) -> int:
    token = secrets.token_hex(16)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(16)
    actual_port = listener.getsockname()[1]
    # Third line: daemon code version, so clients/installers can detect a
    # stale daemon left over from a previous version and restart it instead
    # of continuing to serve old code indefinitely.
    from . import __version__ as _daemon_version

    # newline="\n": text mode on Windows would translate to \r\n and leave a
    # trailing \r on the token when the C++ client reads it with getline().
    state_path().write_text(
        f"{actual_port}\n{token}\n{_daemon_version}\n",
        encoding="ascii", newline="\n")
    global _stop_requested
    _stop_requested = False
    try:
        while True:
            conn, _ = listener.accept()
            handle(conn, token)
            if _stop_requested:
                break
    except KeyboardInterrupt:
        return 0
    finally:
        state_path().unlink(missing_ok=True)
        listener.close()
    return 0


def status() -> dict[str, Any]:
    path = state_path()
    if not path.is_file():
        return {"running": False}
    try:
        parts = path.read_text(encoding="ascii").split()
        port, token = parts[:2]
        info: dict[str, Any] = {"running": True, "port": int(port),
                                "token": token}
        if len(parts) > 2:
            info["version"] = parts[2]
        return info
    except (OSError, ValueError):
        return {"running": False}


def stop() -> bool:
    data = status()
    if not data.get("running"):
        return False
    try:
        with socket.create_connection(("127.0.0.1", data["port"]), timeout=2) as conn:
            conn.sendall(SHUTDOWN)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    # Running as a bare script (`python nupm/daemon.py`) has no package
    # context, so relative imports in handle() would fail and kill the
    # daemon on its first request. Re-enter through the package instead.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from nupm.daemon import serve as _serve

    raise SystemExit(_serve())
