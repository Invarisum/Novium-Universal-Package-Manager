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
    except (OSError, ConnectionError, ValueError):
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
    state_path().write_text(f"{actual_port}\n{token}\n", encoding="ascii")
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
        port, token = path.read_text(encoding="ascii").split()[:2]
        return {"running": True, "port": int(port), "token": token}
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
    raise SystemExit(serve())
