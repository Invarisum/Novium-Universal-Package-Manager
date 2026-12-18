"""Persistent NUPM server so short commands don't pay Python startup cost.

A tiny native client (nupm-fast.exe) connects to this server, sends argv and
gets back stdout/stderr/exit code. The server keeps the CLI modules loaded.
"""
from __future__ import annotations

import contextlib
import io
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

MAGIC = b"NUP2"
LEGACY_MAGIC = b"NUPM"  # pre-flags clients; accepted with flags=0
SHUTDOWN = b"NUPX"  # 4-byte out-of-band stop signal
_stop_requested = False

# Client capability flags (uint32 after the token, protocol v2):
#   bit0 stdout is a TTY, bit1 stderr is a TTY, bit2 stdin is a TTY,
#   bit3 FORCE_COLOR set, bit4 NO_COLOR set, bit5 NOVIUM_TROLL on.
FLAG_STDOUT_TTY = 1
FLAG_STDERR_TTY = 2
FLAG_STDIN_TTY = 4
FLAG_FORCE_COLOR = 8
FLAG_NO_COLOR = 16
FLAG_TROLL = 32
FLAG_TROLL_OFF = 64


class _FdStream(io.TextIOWrapper):
    """Text stream over a dup'd pipe fd reporting the *client's* TTY-ness.

    ux/theme/troll key colour and joke behaviour off stream.isatty();
    inside the daemon the real streams are DEVNULL, so without this
    every daemon-served command would lose colour and troll lines even
    when the user is sitting at an interactive terminal.
    """

    def __init__(self, fd: int, tty: bool) -> None:
        self._tty_flag = tty
        super().__init__(io.FileIO(fd, mode="w", closefd=True),
                         encoding="utf-8", errors="replace",
                         line_buffering=True)

    def isatty(self) -> bool:  # type: ignore[override]
        return self._tty_flag


def idle_seconds() -> float:
    """Seconds of inactivity before the daemon exits on its own (0 = never).

    Defaults to 15 minutes: a frozen (PyInstaller onefile) daemon keeps its
    ``_MEI`` extraction directory alive for as long as it runs, so an
    unbounded daemon makes that directory linger in ``%TEMP%`` until the
    next reboot. Bounded idleness caps the linger window while remaining
    far above normal inter-command gaps.
    """
    raw = os.environ.get("NOVIUM_DAEMON_IDLE_SECONDS", "").strip()
    if not raw:
        return 900.0
    try:
        value = float(raw)
    except ValueError:
        return 900.0
    return value if value > 0 else 0.0


def cleanup_stale_mei_dirs(max_age_seconds: float = 86400.0, *,
                           root: Path | None = None) -> int:
    """Best-effort removal of stale PyInstaller ``_MEI*`` extraction dirs.

    A ``_MEI`` directory only exists while its frozen process runs (or when
    that process died without cleanup). Anything older than a day is stale
    by construction; locked/live ones simply fail to delete and are left
    alone. Returns how many directories were removed.
    """
    base = root if root is not None else Path(tempfile.gettempdir())
    cutoff = time.time() - max(0.0, max_age_seconds)
    removed = 0
    try:
        candidates = list(base.glob("_MEI*"))
    except OSError:
        return 0
    for cand in candidates:
        try:
            if not cand.is_dir() or cand.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(cand, ignore_errors=True)
        if not cand.exists():
            removed += 1
    return removed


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

    # Anchor the daemon's CWD at a stable directory: the child must never
    # inherit the caller's working directory, or it pins that directory
    # (Windows cannot delete a directory that is any process's CWD) and
    # temp/project dirs become undeletable until reboot. Protocol v2 sends
    # the client's CWD per request, so nothing is lost by this.
    anchor = Path(os.environ.get("NOVIUM_HOME", "") or
                  Path.home() / ".novium")
    try:
        anchor.mkdir(parents=True, exist_ok=True)
    except OSError:
        anchor = Path.home()

    flags = 0
    if sys.platform == "win32":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000))
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True, env=env,
                         cwd=str(anchor))
    except (OSError, subprocess.SubprocessError):
        if flags:
            # Job may not allow breakaway; retry with plain detached flags.
            plain = flags & ~getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB",
                                     0x01000000)
            subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=plain, close_fds=True, env=env,
                             cwd=str(anchor))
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
    saved_env: dict[str, str | None] = {}
    saved_cwd: str | None = None
    try:
        magic = _read_exact(conn, 4)
        if magic == SHUTDOWN:
            _stop_requested = True
            return
        if magic not in (MAGIC, LEGACY_MAGIC):
            return
        client_token = _read_exact(conn, int.from_bytes(
            _read_exact(conn, 4), "little")).decode("utf-8", "replace")
        if client_token != token:
            return
        # Protocol v2 clients send capability flags after the token;
        # legacy clients go straight to argc.
        flags = 0
        if magic == MAGIC:
            flags = int.from_bytes(_read_exact(conn, 4), "little")
        argc = int.from_bytes(_read_exact(conn, 4), "little")
        argv: list[str] = []
        for _ in range(min(argc, 256)):
            size = int.from_bytes(_read_exact(conn, 4), "little")
            argv.append(_read_exact(conn, size).decode("utf-8", "replace"))
        # Protocol v2 clients append their working directory: the daemon
        # must execute in the client's project, not its own startup dir.
        client_cwd = ""
        if magic == MAGIC:
            cwd_len = int.from_bytes(_read_exact(conn, 4), "little")
            if cwd_len:
                client_cwd = _read_exact(conn, cwd_len).decode(
                    "utf-8", "replace")
        # Acknowledge receipt immediately: the client uses a short timeout
        # waiting for this byte (a wedged/dead daemon must fail fast), then
        # switches to a long timeout for the actual response, which may
        # legitimately take seconds for first-call imports or installs.
        conn.sendall(b"K")
        from .cli import main

        # Commands executed *by* the daemon must never try to spawn another
        # daemon. cli.main() checks this flag before its best-effort start.
        os.environ["NOVIUM_IN_DAEMON"] = "1"
        # Reproduce the client's terminal capabilities for the duration of
        # this command: colour/troll/interactive checks key off env vars
        # and stream.isatty(), which inside the daemon would otherwise
        # always read as "not a terminal". The client is the source of
        # truth for its own environment, so these are set (or cleared)
        # per-request and restored afterwards.
        def _set_env(key: str, value: str | None) -> None:
            if key not in saved_env:  # pragma: no branch
                saved_env[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

        stderr_tty = bool(flags & FLAG_STDERR_TTY) or bool(flags & FLAG_FORCE_COLOR)
        _set_env("NOVIUM_DAEMON_STDERR_TTY", "1" if stderr_tty else "0")
        _set_env("NOVIUM_DAEMON_STDIN_TTY",
                 "1" if flags & FLAG_STDIN_TTY else "0")
        _set_env("NO_COLOR", "1" if flags & FLAG_NO_COLOR else None)
        if flags & FLAG_TROLL_OFF:
            _set_env("NOVIUM_TROLL", "0")
        elif flags & FLAG_TROLL:
            _set_env("NOVIUM_TROLL", "1")
        else:
            _set_env("NOVIUM_TROLL", None)
        _set_env("FORCE_COLOR", "1" if flags & FLAG_FORCE_COLOR else None)
        if client_cwd:
            try:
                saved_cwd = os.getcwd()
                os.chdir(client_cwd)
            except OSError:
                saved_cwd = None
        # Capture at the OS fd level, not just sys.stdout: handlers spawn
        # child processes (env run, tools) that inherit fds 1/2 directly
        # and would otherwise write into the daemon's DEVNULL stdio,
        # losing their output entirely.
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        readers: list[threading.Thread] = []
        saved_fds: dict[int, int] = {}
        orig_stdout, orig_stderr = sys.stdout, sys.stderr
        r_out = r_err = w_out = w_err = -1
        wrappers: list[io.TextIOWrapper] = []
        # Windows child processes inherit the kernel32 std-handle table,
        # not the CRT fd table that os.dup2 updates — both must point at
        # the capture pipes or child output bypasses capture entirely.
        saved_std_handles: dict[int, int] = {}
        std_handle_dups: list[int] = []

        def _drain(fd: int, sink: list[bytes]) -> None:
            try:
                while True:
                    data = os.read(fd, 65536)
                    if not data:
                        break
                    sink.append(data)
            except OSError:
                pass

        try:
            r_out, w_out = os.pipe()
            r_err, w_err = os.pipe()
            for target_fd, write_fd in ((1, w_out), (2, w_err)):
                saved_fds[target_fd] = os.dup(target_fd)
                os.dup2(write_fd, target_fd)
            if sys.platform == "win32":
                import ctypes
                import msvcrt

                _k32 = ctypes.windll.kernel32
                for std_id, write_fd in ((-11, w_out), (-12, w_err)):
                    saved_std_handles[std_id] = _k32.GetStdHandle(std_id)
                    dup_fd = os.dup(write_fd)
                    std_handle_dups.append(dup_fd)
                    _k32.SetStdHandle(std_id, msvcrt.get_osfhandle(dup_fd))
            os.close(w_out)
            os.close(w_err)
            w_out = w_err = -1
            for r_fd, sink in ((r_out, out_chunks), (r_err, err_chunks)):
                t = threading.Thread(target=_drain, args=(r_fd, sink),
                                     daemon=True)
                t.start()
                readers.append(t)
            sys.stdout = _FdStream(os.dup(1), bool(flags & FLAG_STDOUT_TTY))
            sys.stderr = _FdStream(os.dup(2), bool(flags & FLAG_STDERR_TTY))
            wrappers = [sys.stdout, sys.stderr]
            try:
                code = int(main(argv) or 0)
            except SystemExit as exc:
                code = int(exc.code or 0)
            except Exception as exc:  # never kill the daemon on one bad command
                sys.stderr.write(f"nupm daemon error: {exc}\n")
                code = 1
        finally:
            for w in wrappers:
                with contextlib.suppress(Exception):
                    w.flush()
                    raw = w.detach()
                    raw.close()
            sys.stdout, sys.stderr = orig_stdout, orig_stderr
            if saved_std_handles:
                import ctypes

                # ctypes.windll only exists on Windows (and only in the
                # win32 type stubs mypy sees on Windows runners).
                _windll = getattr(ctypes, "windll", None)
                if _windll is not None:
                    _k32 = _windll.kernel32
                    for std_id, saved_handle in saved_std_handles.items():
                        _k32.SetStdHandle(std_id, saved_handle)
                for dup_handle in std_handle_dups:
                    with contextlib.suppress(OSError):
                        os.close(dup_handle)
            for target_fd, saved in saved_fds.items():
                with contextlib.suppress(OSError):
                    os.dup2(saved, target_fd)
                    os.close(saved)
            for t in readers:
                t.join(timeout=2)
            for fd in (r_out, r_err, w_out, w_err):
                if fd >= 0:
                    with contextlib.suppress(OSError):
                        os.close(fd)
        out_bytes = b"".join(out_chunks)
        err_bytes = b"".join(err_chunks)
        conn.sendall(code.to_bytes(4, "little", signed=True)
                     + len(out_bytes).to_bytes(4, "little") + out_bytes
                     + len(err_bytes).to_bytes(4, "little") + err_bytes)
    except Exception:
        # One bad/hung client (token mismatch, disconnect mid-request,
        # broken pipe writing the response) must never kill the daemon.
        pass
    finally:
        if saved_cwd:
            with contextlib.suppress(OSError):
                os.chdir(saved_cwd)
        for _key, _old in saved_env.items():
            if _old is None:
                os.environ.pop(_key, None)
            else:
                os.environ[_key] = _old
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
    with contextlib.suppress(Exception):
        cleanup_stale_mei_dirs()
    idle = idle_seconds()
    if idle > 0:
        with contextlib.suppress(AttributeError, OSError):
            listener.settimeout(idle)
    try:
        while True:
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                break  # idle: exit so a frozen daemon releases its _MEI dir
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
        port_text, token = parts[:2]
        port = int(port_text)
    except (OSError, ValueError, IndexError):
        return {"running": False}
    # A leftover state file from a dead daemon must not make every caller
    # believe a server is listening (that previously left `daemon start`
    # reporting "already running" forever). Verify the port accepts a
    # connection; the daemon is single-threaded and its accept loop will
    # read EOF on this probe and move on.
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            pass
    except OSError:
        return {"running": False}
    info: dict[str, Any] = {"running": True, "port": port, "token": token}
    if len(parts) > 2:
        info["version"] = parts[2]
    return info


def stop() -> bool:
    data = status()
    if not data.get("running"):
        return False
    try:
        with socket.create_connection(("127.0.0.1", data["port"]), timeout=2) as conn:
            conn.sendall(SHUTDOWN)
    except OSError:
        return False
    with contextlib.suppress(Exception):
        cleanup_stale_mei_dirs()
    return True


if __name__ == "__main__":
    # Running as a bare script (`python nupm/daemon.py`) has no package
    # context, so relative imports in handle() would fail and kill the
    # daemon on its first request. Re-enter through the package instead.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from nupm.daemon import serve as _serve

    raise SystemExit(_serve())
