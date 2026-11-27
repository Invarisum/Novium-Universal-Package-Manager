"""Persistent daemon protocol tests (no real long-lived server)."""
from __future__ import annotations

import socket

from nupm import daemon


def test_state_path_override(tmp_path, monkeypatch):
    target = tmp_path / "daemon.txt"
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    assert daemon.state_path() == target
    assert daemon.status() == {"running": False}
    assert daemon.stop() is False


def test_status_reads_state(tmp_path, monkeypatch):
    target = tmp_path / "daemon.txt"
    target.write_text("54321 abc123\n", encoding="ascii")
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    assert daemon.status() == {"running": True, "port": 54321, "token": "abc123"}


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
            raise KeyboardInterrupt()

        def close(self):
            self.closed = True

    listener = FakeListener()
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
    payload += (1).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + b"x"
    left.sendall(payload)
    daemon.handle(right, "secret")
    header = left.recv(8)
    assert int.from_bytes(header[:4], "little", signed=True) == 1
    left.close()


def test_handle_runs_command_over_socket(monkeypatch):
    left, right = socket.socketpair()
    token = "secret"
    payload = daemon.MAGIC
    payload += len(token).to_bytes(4, "little") + token.encode()
    args = ["joke"]
    payload += len(args).to_bytes(4, "little")
    for arg in args:
        payload += len(arg).to_bytes(4, "little") + arg.encode()

    # Patch cli.main imported inside handle.
    import nupm.cli

    def fake_main(argv):
        print("JOKE")
        return 0

    monkeypatch.setattr(nupm.cli, "main", fake_main)

    left.sendall(payload)
    daemon.handle(right, token)
    header = left.recv(8)
    code = int.from_bytes(header[:4], "little", signed=True)
    size = int.from_bytes(header[4:], "little")
    out = b""
    while len(out) < size:
        out += left.recv(size - len(out))
    assert code == 0 and b"JOKE" in out
    left.close()
