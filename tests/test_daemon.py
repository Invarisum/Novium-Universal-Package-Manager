"""Persistent daemon protocol tests (no real long-lived server)."""
from __future__ import annotations

import socket
from pathlib import Path

from nupm import daemon


def test_read_exact_raises_on_disconnect():
    left, right = socket.socketpair()
    left.close()
    try:
        daemon._read_exact(right, 4)
    except ConnectionError:
        pass
    else:
        raise AssertionError("expected ConnectionError")
    right.close()


def test_stop_sends_magic(monkeypatch):
    monkeypatch.setattr(daemon, "status", lambda: {"running": True, "port": 12345})
    sent = []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

        def sendall(self, data):
            sent.append(data)

    monkeypatch.setattr(daemon.socket, "create_connection", lambda *a, **kw: FakeConn())
    assert daemon.stop() is True
    assert sent == [daemon.SHUTDOWN]


def test_stop_handles_connection_error(monkeypatch):
    monkeypatch.setattr(daemon, "status", lambda: {"running": True, "port": 12345})

    def fail(*_a, **_kw):
        raise OSError("offline")

    monkeypatch.setattr(daemon.socket, "create_connection", fail)
    assert daemon.stop() is False


def test_state_path_override(tmp_path, monkeypatch):
    target = tmp_path / "daemon.txt"
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    assert daemon.state_path() == target
    assert daemon.status() == {"running": False}
    assert daemon.stop() is False


def test_state_path_default(monkeypatch):
    monkeypatch.delenv("NOVIUM_DAEMON_FILE", raising=False)
    assert daemon.state_path().name == "novium-daemon.txt"


def test_handle_catches_system_exit(monkeypatch):
    import nupm.cli

    def exiting(_argv):
        raise SystemExit(7)

    monkeypatch.setattr(nupm.cli, "main", exiting)
    left, right = socket.socketpair()
    payload = daemon.MAGIC + (6).to_bytes(4, "little") + b"secret"
    payload += (0).to_bytes(4, "little")  # capability flags (protocol v2)
    payload += (1).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + b"x"
    payload += (0).to_bytes(4, "little")  # cwd (empty = keep daemon cwd)
    left.sendall(payload)
    daemon.handle(right, "secret")
    assert left.recv(1) == b"K"  # ack byte sent once the request is read
    assert int.from_bytes(left.recv(4), "little", signed=True) == 7
    left.close()


def test_status_ignores_malformed_state(tmp_path, monkeypatch):
    target = tmp_path / "daemon.txt"
    target.write_text("not-a-port\n", encoding="ascii")
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    assert daemon.status() == {"running": False}


def test_status_reads_state(tmp_path, monkeypatch):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    port = listener.getsockname()[1]
    try:
        target = tmp_path / "daemon.txt"
        target.write_text(f"{port} abc123 9.9.9\n", encoding="ascii")
        monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
        assert daemon.status() == {"running": True, "port": port,
                                   "token": "abc123", "version": "9.9.9"}
    finally:
        listener.close()


def test_status_rejects_stale_state(tmp_path, monkeypatch):
    # A state file whose port accepts no connection belongs to a dead
    # daemon; status must not report it as running.
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    dead_port = probe.getsockname()[1]
    probe.close()
    target = tmp_path / "daemon.txt"
    target.write_text(f"{dead_port} abc123\n", encoding="ascii")
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    assert daemon.status() == {"running": False}


def test_serve_writes_state_and_exits(tmp_path, monkeypatch):
    target = tmp_path / "daemon.txt"
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))

    class FakeListener:
        def __init__(self):
            self.closed = False

        def setsockopt(self, *_a):
            pass

        def bind(self, *_a):
            pass

        def listen(self, *_a):
            pass

        def getsockname(self):
            return ("127.0.0.1", 41234)

        def accept(self):
            if not hasattr(self, "served"):
                self.served = True
                return prepared_server, ("127.0.0.1", 1234)
            raise KeyboardInterrupt()

        def close(self):
            self.closed = True

    listener = FakeListener()
    prepared_client, prepared_server = socket.socketpair()
    prepared_client.close()
    monkeypatch.setattr(daemon.socket, "socket", lambda *a, **kw: listener)
    assert daemon.serve() == 0
    assert not target.exists()  # state written then cleaned up on exit


def test_handle_rejects_bad_magic_and_token():
    left, right = socket.socketpair()
    left.sendall(b"BAD!" + b"\x00\x00\x00\x00")
    daemon.handle(right, "secret")
    left.close()

    left, right = socket.socketpair()
    payload = daemon.MAGIC + (4).to_bytes(4, "little") + b"wrong"
    left.sendall(payload)
    daemon.handle(right, "secret")
    left.close()


def test_handle_survives_command_error(monkeypatch):
    import nupm.cli

    def boom(_argv):
        raise RuntimeError("boom")

    monkeypatch.setattr(nupm.cli, "main", boom)
    left, right = socket.socketpair()
    payload = daemon.MAGIC + (6).to_bytes(4, "little") + b"secret"
    payload += (0).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + b"x"
    payload += (0).to_bytes(4, "little")  # cwd
    left.sendall(payload)
    daemon.handle(right, "secret")
    assert left.recv(1) == b"K"
    header = left.recv(8)
    assert int.from_bytes(header[:4], "little", signed=True) == 1
    left.close()


def test_handle_runs_command_over_socket(monkeypatch):
    left, right = socket.socketpair()
    token = "secret"
    payload = daemon.MAGIC
    payload += len(token).to_bytes(4, "little") + token.encode()
    payload += (0).to_bytes(4, "little")  # capability flags (protocol v2)
    args = ["joke"]
    payload += len(args).to_bytes(4, "little")
    for arg in args:
        payload += len(arg).to_bytes(4, "little") + arg.encode()
    payload += (0).to_bytes(4, "little")  # cwd

    # Patch cli.main imported inside handle.
    import nupm.cli

    def fake_main(argv):
        print("JOKE")
        return 0

    monkeypatch.setattr(nupm.cli, "main", fake_main)

    left.sendall(payload)
    daemon.handle(right, token)
    assert left.recv(1) == b"K"
    header = left.recv(8)
    code = int.from_bytes(header[:4], "little", signed=True)
    size = int.from_bytes(header[4:], "little")
    out = b""
    while len(out) < size:
        out += left.recv(size - len(out))
    assert code == 0 and b"JOKE" in out
    left.close()


def test_handle_propagates_client_capability_flags(monkeypatch):
    """Protocol v2 flags reproduce the client's TTY/colour/troll context
    inside the daemon, and the daemon env is restored afterwards."""
    import os
    import sys

    import nupm.cli

    seen: dict[str, object] = {}

    def fake_main(argv):
        seen["stderr_tty"] = sys.stderr.isatty()
        seen["env_tty"] = os.environ.get("NOVIUM_DAEMON_STDERR_TTY")
        seen["troll"] = os.environ.get("NOVIUM_TROLL")
        seen["no_color"] = os.environ.get("NO_COLOR")
        seen["cwd"] = os.getcwd()
        return 0

    monkeypatch.setattr(nupm.cli, "main", fake_main)
    monkeypatch.delenv("NOVIUM_TROLL", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    left, right = socket.socketpair()
    token = "secret"
    flags = daemon.FLAG_STDERR_TTY | daemon.FLAG_FORCE_COLOR | daemon.FLAG_TROLL
    payload = daemon.MAGIC
    payload += len(token).to_bytes(4, "little") + token.encode()
    payload += flags.to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + (6).to_bytes(4, "little") + b"doctor"
    client_cwd = str(Path(__file__).parent)
    payload += len(client_cwd).to_bytes(4, "little") + client_cwd.encode()
    before_cwd = os.getcwd()
    left.sendall(payload)
    daemon.handle(right, token)
    assert left.recv(1) == b"K"
    left.recv(8)
    left.close()
    assert seen == {"stderr_tty": True, "env_tty": "1",
                    "troll": "1", "no_color": None, "cwd": client_cwd}
    assert os.getcwd() == before_cwd  # restored after handling
    # Per-request env must not leak into the daemon's own environment.
    assert "NOVIUM_TROLL" not in os.environ
    assert "NOVIUM_DAEMON_STDERR_TTY" not in os.environ

    # Explicit troll opt-out (bit 6) reaches the handler as NOVIUM_TROLL=0.
    seen.clear()
    left, right = socket.socketpair()
    payload = daemon.MAGIC
    payload += len(token).to_bytes(4, "little") + token.encode()
    payload += daemon.FLAG_TROLL_OFF.to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + (6).to_bytes(4, "little") + b"doctor"
    payload += (0).to_bytes(4, "little")
    left.sendall(payload)
    daemon.handle(right, token)
    assert left.recv(1) == b"K"
    left.recv(8)
    left.close()
    assert seen["troll"] == "0"
    assert "NOVIUM_TROLL" not in os.environ


def test_handle_captures_child_process_output(monkeypatch):
    """Handlers spawn children inheriting fds 1/2; their output must be
    captured too (OS-level pipe capture), not lost to the daemon DEVNULL."""
    import subprocess
    import sys

    import nupm.cli

    def fake_main(argv):
        subprocess.run([sys.executable, "-c", "print('CHILD_OK')"], check=False)
        print("PARENT_OK")
        return 0

    monkeypatch.setattr(nupm.cli, "main", fake_main)
    left, right = socket.socketpair()
    token = "secret"
    payload = daemon.MAGIC
    payload += len(token).to_bytes(4, "little") + token.encode()
    payload += (0).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + (6).to_bytes(4, "little") + b"doctor"
    payload += (0).to_bytes(4, "little")
    left.sendall(payload)
    daemon.handle(right, token)
    assert left.recv(1) == b"K"
    header = left.recv(8)
    size = int.from_bytes(header[4:], "little")
    out = b""
    while len(out) < size:
        out += left.recv(size - len(out))
    left.close()
    assert b"PARENT_OK" in out
    assert b"CHILD_OK" in out
