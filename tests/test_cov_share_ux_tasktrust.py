"""Coverage-focused hermetic tests for ``share``, ``ux`` and ``tasktrust``.

Everything here stays local: share servers bind to 127.0.0.1 on an ephemeral
port, trust stores live under ``tmp_path``, and prompts/env/stdin are patched.
No test reaches the network or touches a user's real state.
"""
from __future__ import annotations

import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nupm import share, tasktrust, ux
from nupm.guard import SecurityError
from nupm.tasktrust import TaskDenied

# =========================================================================== #
# share helpers / fixtures                                                      #
# =========================================================================== #


@pytest.fixture
def share_factory(tmp_path: Path):
    """Yield a loopback server factory that is torn down after each test."""
    running: list[tuple[Any, Any]] = []

    def start(**overrides: Any) -> tuple[str, Path]:
        config: dict[str, Any] = {
            "root": tmp_path / "share",
            "host": "127.0.0.1",
            "port": 0,
            "token": "",
            "allow_upload": False,
            "max_upload_bytes": share.DEFAULT_MAX_UPLOAD_BYTES,
        }
        config.update(overrides)
        server, thread, port = share._start_background(**config)
        running.append((server, thread))
        return f"127.0.0.1:{port}", Path(config["root"])

    yield start

    for server, thread in running:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive()


def _raw_request(port: int, request_line: str, headers: dict[str, str],
                 body: bytes = b"", *, half_close: bool = True) -> bytes:
    """Send a raw HTTP request over loopback and return the full response."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        raw = f"{request_line}\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n"
        for key, value in headers.items():
            raw += f"{key}: {value}\r\n"
        sock.sendall(raw.encode("latin-1") + b"\r\n" + body)
        if half_close:
            sock.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks)


# =========================================================================== #
# share: parsing helpers                                                        #
# =========================================================================== #


@pytest.mark.parametrize("bad", [0, -1, 65536, 70000])
def test_parse_peer_validates_default_port(bad: int) -> None:
    with pytest.raises(ValueError):
        share.parse_peer("host", bad)
    with pytest.raises(ValueError):
        share.base_url("host", bad)


@pytest.mark.parametrize("peer", ["[::1]:abc", "[::1]:", "[::1]:0",
                                  "[::1]:65536", "[]", "[abcd]:70000"])
def test_parse_peer_rejects_bad_bracketed_ports(peer: str) -> None:
    with pytest.raises(ValueError):
        share.parse_peer(peer)


def test_parse_peer_bare_ipv6_and_whitespace() -> None:
    assert share.parse_peer("  2001:db8::1  ", 1234) == ("2001:db8::1", 1234)
    assert share.base_url("::1", 8901) == "http://[::1]:8901"
    assert share.parse_peer("[fe80::1%25lo0]:99") == ("fe80::1%25lo0", 99)


def test_eq_handles_unicode_and_unencodable_values() -> None:
    assert share._eq("café", "café") is True
    assert share._eq("café", "cafe") is False
    # Surrogates are unencodable as strict UTF-8; the "replace" handler makes
    # both sides b"?" so they compare equal.
    assert share._eq("\ud800", "\ud800") is True
    assert share._eq("\ud800", "\udc00") is True


@pytest.mark.parametrize("name", [
    "", ".", "..", "a\x00b", "a\x7fb", "/abs", "\\abs", "C:evil",
    "C:\\evil", "a/b", "a\\b", "a:b",
])
def test_validate_name_syntax_rejects(name: str) -> None:
    with pytest.raises(ValueError):
        share._validate_name_syntax(name)


def test_validate_name_syntax_accepts_unicode_and_spaces() -> None:
    assert share._validate_name_syntax("café 文件.txt") == "café 文件.txt"
    assert share._validate_name_syntax(" spaced name .txt ") == " spaced name .txt "


def test_resolve_name_rejects_non_direct_child(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()

    def nested(*_args: Any) -> Path:
        return root / "nested" / "x"

    monkeypatch.setattr(share, "safe_resolve", nested)
    with pytest.raises(ValueError, match="not a direct child"):
        share._resolve_name(root, "x")


def test_resolve_name_wraps_security_error(monkeypatch: pytest.MonkeyPatch,
                                          tmp_path: Path) -> None:
    def reject(*_args: Any) -> Path:
        raise SecurityError("nope")

    monkeypatch.setattr(share, "safe_resolve", reject)
    with pytest.raises(ValueError, match="nope"):
        share._resolve_name(tmp_path, "x")


class _FakeRfile:
    def __init__(self, behavior: Any) -> None:
        self.behavior = behavior
        self.reads: list[int] = []

    def read(self, size: int) -> bytes:
        self.reads.append(size)
        if isinstance(self.behavior, OSError):
            raise self.behavior
        if isinstance(self.behavior, list):
            return self.behavior.pop(0)
        return self.behavior


def test_drain_body_handles_oserror_eof_and_multiple_chunks() -> None:
    share._ShareHandler._drain_body(SimpleNamespace(rfile=_FakeRfile(OSError("boom"))), 100)
    empty = _FakeRfile(b"")
    share._ShareHandler._drain_body(SimpleNamespace(rfile=empty), 100)
    assert empty.reads == [100]

    many = _FakeRfile([b"a" * 10, b"b" * 10, b""])
    share._ShareHandler._drain_body(SimpleNamespace(rfile=many), 1 << 20)
    assert len(many.reads) == 3


# =========================================================================== #
# share: server error paths                                                     #
# =========================================================================== #


def test_index_scandir_failure_returns_500(share_factory, tmp_path: Path) -> None:
    peer, root = share_factory()
    root.rmdir()  # make os.scandir(root) fail
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"http://{peer}/index.json", timeout=5)
    assert exc.value.code == 500
    assert json.loads(exc.value.read()) == {"error": "cannot read root"}


def test_index_skips_entries_that_raise_oserror(share_factory,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    peer, root = share_factory()
    (root / "good.txt").write_bytes(b"ok")

    class FakeEntry:
        def __init__(self, name: str, broken: bool) -> None:
            self.name = name
            self.broken = broken

        def is_file(self, follow_symlinks: bool = False) -> bool:
            if self.broken:
                raise OSError("vanished")
            return True

        def stat(self, follow_symlinks: bool = False) -> Any:
            if self.broken:
                raise OSError("vanished")
            return SimpleNamespace(st_size=2, st_mtime=1.0)

    def fake_scandir(path: Any):
        return [FakeEntry("bad.txt", True), FakeEntry("good.txt", False)]

    monkeypatch.setattr(share.os, "scandir", fake_scandir)
    files = share.list_files(peer, timeout=5)
    assert [item["name"] for item in files] == ["good.txt"]


def test_head_on_json_endpoint_sends_no_body(share_factory) -> None:
    peer, root = share_factory()
    (root / "f.txt").write_bytes(b"abc")
    request = urllib.request.Request(f"http://{peer}/index.json", method="HEAD")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        assert int(response.headers.get("Content-Length", "0")) > 0
        assert response.read() == b""


def test_post_to_unknown_route_is_404(share_factory) -> None:
    peer, _root = share_factory()
    request = urllib.request.Request(f"http://{peer}/nope", data=b"payload", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 404
    assert json.loads(exc.value.read()) == {"error": "not found"}


def test_upload_without_content_length_is_411(share_factory) -> None:
    peer, _root = share_factory(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(port, "POST /upload HTTP/1.1", {"X-Nupm-Name": "f.txt"})
    assert b"411" in response.split(b"\r\n", 1)[0]
    assert b"content length required" in response


def test_upload_with_invalid_content_length_is_400(share_factory) -> None:
    peer, _root = share_factory(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(
        port, "POST /upload HTTP/1.1",
        {"Content-Length": "abc", "X-Nupm-Name": "f.txt"}, b"data",
    )
    assert b"400" in response.split(b"\r\n", 1)[0]
    assert b"invalid content length" in response


def test_upload_incomplete_body_is_400(share_factory) -> None:
    peer, _root = share_factory(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(
        port, "POST /upload HTTP/1.1",
        {"Content-Length": "100", "X-Nupm-Name": "f.txt"}, b"short",
    )
    assert b"400" in response.split(b"\r\n", 1)[0]
    assert b"incomplete body" in response


def test_upload_read_oserror_is_400(tmp_path: Path) -> None:
    calls: list[tuple[int, dict[str, Any]]] = []

    class Handler:
        command = "POST"
        headers = {"Content-Length": "5", "X-Nupm-Name": "f.txt"}
        rfile = _FakeRfile(OSError("read failed"))

        def _config(self) -> Any:
            return SimpleNamespace(root=tmp_path, allow_upload=True, max_upload_bytes=100)

        def _drain_body(self, limit: int) -> None:
            return None

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            calls.append((status, payload))

    share._ShareHandler._serve_upload(Handler())
    assert calls == [(400, {"error": "failed to read body"})]


def test_upload_store_failure_returns_500(share_factory,
                                         monkeypatch: pytest.MonkeyPatch,
                                         tmp_path: Path) -> None:
    peer, root = share_factory(allow_upload=True)

    def no_mkstemp(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("no space")

    monkeypatch.setattr(share.tempfile, "mkstemp", no_mkstemp)
    source = tmp_path / "src.txt"
    source.write_bytes(b"data")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 500
    assert json.loads(exc.value.read()) == {"error": "cannot store upload"}
    assert not list(root.glob(".nupm-upload-*"))


def test_upload_replace_failure_cleans_temp(share_factory,
                                            monkeypatch: pytest.MonkeyPatch,
                                            tmp_path: Path) -> None:
    peer, root = share_factory(allow_upload=True)
    real_replace = share.os.replace

    def bad_replace(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("replace failed")

    monkeypatch.setattr(share.os, "replace", bad_replace)
    source = tmp_path / "src.txt"
    source.write_bytes(b"data")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 500
    monkeypatch.setattr(share.os, "replace", real_replace)
    assert not list(root.glob(".nupm-upload-*"))
    assert not (root / "src.txt").exists()


def test_authorized_post_drains_body_on_bad_token(share_factory,
                                                  tmp_path: Path) -> None:
    peer, root = share_factory(token="secret", allow_upload=True)
    source = tmp_path / "s.txt"
    source.write_bytes(b"x" * 100)
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, token="wrong", timeout=5)
    assert exc.value.code == 401
    assert not (root / "s.txt").exists()


def test_unicode_token_is_compared_correctly(share_factory, tmp_path: Path) -> None:
    # HTTP headers are latin-1 on the wire, so use latin-1-representable
    # non-ASCII characters; _eq still compares their UTF-8 encodings.
    token = "sécret-ü"
    peer, root = share_factory(token=token)
    (root / "f.txt").write_bytes(b"data")
    assert share.list_files(peer, token=token, timeout=5)[0]["name"] == "f.txt"
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.list_files(peer, token="wrong", timeout=5)
    assert exc.value.code == 401


# =========================================================================== #
# share: client / lifecycle helpers                                             #
# =========================================================================== #


def test_make_server_rejects_negative_upload_cap(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        share._start_background(tmp_path, max_upload_bytes=-1)


class _FakeServer:
    def __init__(self, root: Path, *, interrupt: bool) -> None:
        self.root = root
        self.server_port = 4242
        self.calls: list[str] = []
        self.interrupt = interrupt

    def serve_forever(self) -> None:
        self.calls.append("serve")
        if self.interrupt:
            raise KeyboardInterrupt

    def shutdown(self) -> None:
        self.calls.append("shutdown")

    def server_close(self) -> None:
        self.calls.append("close")


@pytest.mark.parametrize("interrupt", [True, False])
def test_start_server_always_cleans_up(monkeypatch: pytest.MonkeyPatch,
                                       tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                       interrupt: bool) -> None:
    server = _FakeServer(tmp_path, interrupt=interrupt)
    monkeypatch.setattr(share, "_make_server", lambda *_a, **_k: server)
    share.start_server(tmp_path, host="127.0.0.1", port=0, token="t", allow_upload=True)
    assert server.calls == ["serve", "shutdown", "close"]
    out = capsys.readouterr().out
    assert "serving" in out and "upload=on" in out and "auth=on" in out


class _FakeResponse:
    def __init__(self, payload: bytes, *, headers: dict[str, str] | None = None,
                 chunks: list[bytes] | None = None) -> None:
        self.payload = payload
        self.headers = headers or {}
        self.chunks = chunks

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: Any) -> bool:
        return False

    def read(self, _size: int = -1) -> bytes:
        if self.chunks is not None:
            return self.chunks.pop(0) if self.chunks else b""
        return self.payload


def test_list_files_rejects_non_list_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(share, "_request",
                        lambda *_a, **_k: _FakeResponse(b'{"files": "oops"}'))
    with pytest.raises(ValueError, match="files is not a list"):
        share.list_files("127.0.0.1:1")


def test_pull_file_detects_truncated_response(monkeypatch: pytest.MonkeyPatch,
                                              tmp_path: Path) -> None:
    response = _FakeResponse(b"", headers={"Content-Length": "99"},
                             chunks=[b"abc", b""])
    monkeypatch.setattr(share, "_request", lambda *_a, **_k: response)
    with pytest.raises(ValueError, match="truncated response"):
        share.pull_file("127.0.0.1:1", "f.txt", tmp_path / "got.txt")
    assert not (tmp_path / "got.txt").exists()
    assert not list(tmp_path.glob(".nupm-pull-*"))


def test_push_file_requires_regular_source(share_factory, tmp_path: Path) -> None:
    peer, _root = share_factory(allow_upload=True)
    with pytest.raises(ValueError, match="not a regular file"):
        share.push_file(peer, tmp_path / "missing.txt")


def test_push_file_rejects_malformed_reply(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path) -> None:
    source = tmp_path / "s.txt"
    source.write_bytes(b"data")
    monkeypatch.setattr(share, "_request", lambda *_a, **_k: _FakeResponse(b"[1,2]"))
    with pytest.raises(ValueError, match="malformed upload response"):
        share.push_file("127.0.0.1:1", source)


# =========================================================================== #
# ux                                                                            #
# =========================================================================== #


@pytest.fixture(autouse=True)
def _clean_ux_state() -> Any:
    ux._state.update(ux._DEFAULTS)
    ux._depth = 0
    yield
    ux._state.update(ux._DEFAULTS)
    ux._depth = 0


@pytest.fixture(autouse=True)
def _clear_ux_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NOVIUM_AGENT", "NOVIUM_QUIET", "NOVIUM_JSON", "NOVIUM_YES",
                 "NOVIUM_NON_INTERACTIVE", "NOVIUM_VERBOSE", "NOVIUM_EXPLAIN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def tty_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ux.sys, "stdin", SimpleNamespace(isatty=lambda: True))


def _ns(**overrides: bool) -> SimpleNamespace:
    defaults = {
        "quiet": False, "global_json": False, "global_yes": False,
        "non_interactive": False, "verbose": False, "explain": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


@pytest.mark.parametrize("attr,flag", [
    ("quiet", "quiet"), ("global_json", "json"), ("global_yes", "yes"),
    ("non_interactive", "non_interactive"), ("verbose", "verbose"),
    ("explain", "explain"),
])
def test_each_namespace_flag_sets_only_its_state(tty_stdin: None, attr: str,
                                                  flag: str) -> None:
    with ux.session(_ns(**{attr: True})):
        assert ux.flag(flag) is True
        for other in ("quiet", "json", "yes", "non_interactive", "verbose", "explain"):
            if other != flag:
                assert ux.flag(other) is False


@pytest.mark.parametrize("env_name,flag", [
    ("NOVIUM_QUIET", "quiet"), ("NOVIUM_JSON", "json"), ("NOVIUM_YES", "yes"),
    ("NOVIUM_NON_INTERACTIVE", "non_interactive"), ("NOVIUM_VERBOSE", "verbose"),
    ("NOVIUM_EXPLAIN", "explain"),
])
def test_each_env_preset_sets_its_flag(monkeypatch: pytest.MonkeyPatch,
                                       tty_stdin: None, env_name: str,
                                       flag: str) -> None:
    monkeypatch.setenv(env_name, "TRUE")
    with ux.session(_ns()):
        assert ux.flag(flag) is True


def test_agent_preset_forces_quiet_and_non_interactive(monkeypatch: pytest.MonkeyPatch,
                                                       tty_stdin: None) -> None:
    monkeypatch.setenv("NOVIUM_AGENT", "1")
    with ux.session(_ns()):
        assert ux.flag("quiet") is True
        assert ux.flag("non_interactive") is True
        assert ux.flag("yes") is False


def test_non_tty_stdin_forces_non_interactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ux.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with ux.session(_ns()):
        assert ux.flag("non_interactive") is True


def test_flags_combine_from_namespace_and_env(monkeypatch: pytest.MonkeyPatch,
                                              tty_stdin: None) -> None:
    monkeypatch.setenv("NOVIUM_VERBOSE", "on")
    with ux.session(_ns(quiet=True, global_yes=True)):
        assert ux.flag("quiet") is True
        assert ux.flag("yes") is True
        assert ux.flag("verbose") is True
        assert ux.flag("non_interactive") is False


@pytest.mark.parametrize("raw,expected", [
    ("1", True), ("TRUE", True), (" yes ", True), ("On", True),
    ("0", False), ("false", False), ("no", False), ("off", False),
    ("", False), ("  ", False), ("garbage", False),
])
def test_env_flag_value_parsing(monkeypatch: pytest.MonkeyPatch, raw: str,
                                expected: bool) -> None:
    monkeypatch.setenv("NUPM_COV_FLAG", raw)
    assert ux._env_flag("NUPM_COV_FLAG") is expected


def test_flag_unknown_name_is_false() -> None:
    assert ux.flag("does-not-exist") is False


def test_quiet_suppresses_all_output(capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns(quiet=True, verbose=True, explain=True)):
        ux.note("note")
        ux.detail("detail")
        ux.hint("hint")
        ux.warn("warn")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_detail_needs_verbose_or_explain(monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns()):
        ux.detail("hidden")
    assert capsys.readouterr().out == ""

    with ux.session(_ns(verbose=True)):
        ux.detail("verbose-line")
    assert "verbose-line" in capsys.readouterr().out

    with ux.session(_ns(explain=True)):
        ux.detail("explain-line")
    assert "explain-line" in capsys.readouterr().out


def test_hint_and_warn_formats(capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns()):
        ux.note("working")
        ux.hint("nupm doctor")
        ux.warn("careful")
    out, err = capsys.readouterr()
    assert out == "working\nTry: nupm doctor\n"
    assert err == "nupm: heads up: careful\n"


def test_confirm_yes_flag_skips_prompt(monkeypatch: pytest.MonkeyPatch,
                                       tty_stdin: None) -> None:
    def no_input(_prompt: str = "") -> str:
        raise AssertionError("input must not be called")

    monkeypatch.setattr("builtins.input", no_input)
    with ux.session(_ns(global_yes=True, non_interactive=True)):
        assert ux.confirm("Apply?") is True


def test_confirm_non_interactive_defaults_and_quiet(capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns(non_interactive=True)):
        assert ux.confirm("Apply?") is False
    err = capsys.readouterr().err
    assert "non-interactive; declining (Apply?)" in err
    assert "re-run with --yes" in err

    with ux.session(_ns(non_interactive=True)):
        assert ux.confirm("Apply?", default=True) is True
    capsys.readouterr()

    with ux.session(_ns(quiet=True, non_interactive=True)):
        assert ux.confirm("Apply?") is False
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("default", [False, True])
def test_confirm_eof_returns_default(monkeypatch: pytest.MonkeyPatch,
                                     tty_stdin: None,
                                     capsys: pytest.CaptureFixture[str],
                                     default: bool) -> None:
    def eof(_prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    with ux.session(_ns()):
        assert ux.confirm("Apply?", default=default) is default
    assert capsys.readouterr().out == "\n"


def test_confirm_tty_answers_are_case_insensitive(monkeypatch: pytest.MonkeyPatch,
                                                  tty_stdin: None) -> None:
    prompts: list[str] = []
    answers = iter(["y", "yes", "n", "garbage", "", "Y", "YES"])

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    with ux.session(_ns()):
        assert ux.confirm("A") is True
        assert ux.confirm("B") is True
        assert ux.confirm("C") is False
        assert ux.confirm("D") is False
        assert ux.confirm("E") is False  # empty -> default False
        assert ux.confirm("F", default=True) is True
        assert ux.confirm("G", default=True) is True
    assert "[y/N]" in prompts[0]
    assert "[Y/n]" in prompts[5]


def test_progress_quiet_and_json_suppress_everything(tty_stdin: None,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns(quiet=True)):
        progress = ux.Progress("p")
        progress(1024, 2048)
        progress.finish()
    assert capsys.readouterr().err == ""

    with ux.session(_ns(global_json=True)):
        progress = ux.Progress("p")
        progress(1024, 2048)
        progress.finish()
    assert capsys.readouterr().err == ""


def test_progress_unknown_total_uses_byte_line(monkeypatch: pytest.MonkeyPatch,
                                               tty_stdin: None,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(ux.time, "monotonic", lambda: 1000.0)
    with ux.session(_ns()):
        progress = ux.Progress("p", interval=0)
        progress(2048, None)
        progress.finish()
    err = capsys.readouterr().err
    assert "2.0KB" in err
    assert "elapsed" in err
    assert "in 0.0s" in err


def test_progress_throttles_rapid_updates(monkeypatch: pytest.MonkeyPatch,
                                          tty_stdin: None,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    # Start well after 0 so the first update is not throttled by the
    # _last = 0.0 initialization.
    times = iter([1000.0, 1000.0, 1000.01, 1000.5])
    monkeypatch.setattr(ux.time, "monotonic", lambda: next(times))
    with ux.session(_ns()):
        progress = ux.Progress("p", interval=1.0, min_bytes=0)
        progress(100, 1000)   # printed
        progress(100, 1000)   # throttled
        progress.finish()
    assert capsys.readouterr().err.count("\r") == 2


def test_progress_completion_bypasses_throttle(monkeypatch: pytest.MonkeyPatch,
                                               tty_stdin: None,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    times = iter([0.0, 0.0, 0.0])
    monkeypatch.setattr(ux.time, "monotonic", lambda: next(times))
    with ux.session(_ns()):
        progress = ux.Progress("p", interval=1.0, min_bytes=0)
        progress(100, 100)  # done == total
        progress(0, 100)    # still done == total, so no throttle
    assert capsys.readouterr().err.count("\r") == 2


def test_progress_min_bytes_suppresses_line(tty_stdin: None,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    with ux.session(_ns()):
        progress = ux.Progress("p", min_bytes=100)
        progress(50, 50)
        progress(1000, None)
        progress.finish()
    assert capsys.readouterr().err == ""


def test_no_color_env_does_not_add_ansi(monkeypatch: pytest.MonkeyPatch,
                                        tty_stdin: None,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    # ux.Progress is deliberately plain text; NO_COLOR cannot change that.
    monkeypatch.setenv("NO_COLOR", "1")
    with ux.session(_ns()):
        progress = ux.Progress("p", interval=0, min_bytes=0)
        progress(2048, 2048)
        progress.finish()
    assert "\x1b[" not in capsys.readouterr().err


def test_duration_boundaries() -> None:
    assert ux.duration(-5) == "0.0s"
    assert ux.duration(0) == "0.0s"
    assert ux.duration(1.25) == "1.2s"
    assert ux.duration(59.9) == "59.9s"
    assert ux.duration(60) == "1m 0s"
    assert ux.duration(75) == "1m 15s"
    assert ux.duration(3600) == "60m 0s"


def test_seconds_uses_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ux.time, "monotonic", lambda: 125.0)
    assert ux.seconds(50.0) == "1m 15s"


def test_human_bytes_boundaries() -> None:
    assert ux.human_bytes(0) == "0B"
    assert ux.human_bytes(1023) == "1023B"
    assert ux.human_bytes(1024) == "1.0KB"
    assert ux.human_bytes(1024 ** 2) == "1.0MB"
    assert ux.human_bytes(1024 ** 3) == "1.0GB"
    assert ux.human_bytes(1024 ** 4) == "1.0TB"
    assert ux.human_bytes(1024 ** 5) == "1024.0TB"


def test_nested_session_scoping_and_reset(tty_stdin: None) -> None:
    assert ux.in_session() is False
    with ux.session(_ns(quiet=True)):
        assert ux.in_session() is True
        assert ux.flag("quiet") is True
        with ux.session(_ns(quiet=False, verbose=True)):
            assert ux.in_session() is True
            assert ux.flag("quiet") is True      # inner inherits, never reconfigures
            assert ux.flag("verbose") is False
        assert ux.flag("quiet") is True          # inner exit does not reset
        assert ux.flag("verbose") is False
    assert ux.in_session() is False
    assert ux.flag("quiet") is False             # outermost exit resets
    assert ux.flag("verbose") is False


def test_session_without_namespace_uses_defaults(tty_stdin: None) -> None:
    with ux.session(None):
        assert ux.in_session() is True
        assert ux.flag("quiet") is False
        assert ux.flag("non_interactive") is False
    assert ux.in_session() is False


# =========================================================================== #
# tasktrust                                                                     #
# =========================================================================== #


@pytest.fixture(autouse=True)
def _tasktrust_hermetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOVIUM_TASK_POLICY", raising=False)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))

    def no_input(_prompt: str = "") -> str:
        raise AssertionError("input must not be called")

    monkeypatch.setattr("builtins.input", no_input)


def test_normalize_repairs_non_string_command(tmp_path: Path) -> None:
    path = tasktrust.trust_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"allow": [{"hash": "h", "command": 123}]}), encoding="utf-8")
    assert tasktrust.load_trust(tmp_path)["allow"] == [{"hash": "h", "command": ""}]


def test_normalize_version_bool_and_non_mapping_root() -> None:
    assert tasktrust._normalize({"version": True})["version"] == 1
    assert tasktrust._normalize([1, 2, 3]) == {
        "version": 1, "allow": [], "deny": [], "policy": "ask",
    }
    assert tasktrust._normalize({"version": 0, "policy": 99})["version"] == 1


def test_save_trust_failure_before_temp_created(monkeypatch: pytest.MonkeyPatch,
                                                tmp_path: Path) -> None:
    def no_temp(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("no temp file")

    monkeypatch.setattr(tasktrust.tempfile, "NamedTemporaryFile", no_temp)
    with pytest.raises(OSError):
        tasktrust.save_trust(tmp_path, {"policy": "always"})


def test_save_trust_failure_after_temp_created(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    bad = tasktrust.trust_file(tmp_path).parent / ".task-trust-bad.tmp"

    def bad_replace(_src: Any, _dst: Any) -> Any:
        raise OSError("replace failed")

    # Force the write itself to fail after the temp file has a name, so the
    # finally block must remove it.
    class BrokenHandle:
        name = str(bad)

        def __enter__(self) -> BrokenHandle:
            return self

        def __exit__(self, *_args: Any) -> bool:
            return False

        def write(self, _payload: str) -> None:
            raise OSError("disk full")

        def flush(self) -> None:
            return None

        def fileno(self) -> int:
            raise OSError("no fd")

    def fake_temp(*_args: Any, **_kwargs: Any) -> BrokenHandle:
        return BrokenHandle()

    monkeypatch.setattr(tasktrust.tempfile, "NamedTemporaryFile", fake_temp)
    with pytest.raises(OSError):
        tasktrust.save_trust(tmp_path, {"policy": "always"})


@pytest.mark.parametrize("value", [None, 123, [], {}, "  ", "maybe", True])
def test_clean_mode_rejects_invalid_values(value: Any) -> None:
    assert tasktrust._clean_mode(value) is None


@pytest.mark.parametrize("value,expected", [
    ("ASK", "ask"), (" Always ", "always"), ("NeVeR", "never"),
])
def test_clean_mode_normalizes_valid_values(value: str, expected: str) -> None:
    assert tasktrust._clean_mode(value) == expected


def test_policy_for_falls_back_to_ask_when_store_unreadable(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(_project: Path) -> dict[str, Any]:
        raise RuntimeError("disk gone")

    monkeypatch.setattr(tasktrust, "load_trust", boom)
    assert tasktrust.policy_for(tmp_path) == "ask"
    assert tasktrust.policy_for(tmp_path,
                                env={"NOVIUM_TASK_POLICY": "bogus"}) == "ask"

    def bogus_store(_project: Path) -> dict[str, Any]:
        return {"policy": "not-a-mode"}

    monkeypatch.setattr(tasktrust, "load_trust", bogus_store)
    assert tasktrust.policy_for(tmp_path) == "ask"


@pytest.mark.parametrize("exc_type", [OSError, ValueError, AttributeError])
def test_stdin_is_tty_handles_broken_streams(monkeypatch: pytest.MonkeyPatch,
                                            tmp_path: Path,
                                            exc_type: type[Exception]) -> None:
    class Broken:
        def isatty(self) -> bool:
            raise exc_type("broken stdin")

    monkeypatch.setattr(sys, "stdin", Broken())
    assert tasktrust._stdin_is_tty() is False
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo broken", tmp_path)


def test_stdin_is_tty_handles_missing_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", None)
    assert tasktrust._stdin_is_tty() is False


def test_explainer_exception_is_suppressed(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return "y"

    monkeypatch.setattr("builtins.input", fake_input)

    def exploder(_command: str) -> None:
        raise RuntimeError("explainer failed")

    assert tasktrust.check_task("echo explain", tmp_path, explainer=exploder) is True
    assert len(prompts) == 1


def test_non_callable_explainer_is_ignored(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _prompt="": "y")
    assert tasktrust.check_task("echo noncallable", tmp_path,
                                explainer="not callable") is True


def test_allow_deny_clear_edge_cases(tmp_path: Path) -> None:
    # Whitespace-normalized hashes make a spaced approval match a clean command.
    tasktrust.allow_command(tmp_path, "  echo spaced  ")
    assert tasktrust.check_task("echo spaced", tmp_path, non_interactive=True) is True
    assert len(tasktrust.list_trusted(tmp_path)) == 1

    tasktrust.deny_command(tmp_path, "echo spaced")
    with pytest.raises(TaskDenied):
        tasktrust.check_task("  echo spaced  ", tmp_path, non_interactive=True)
    assert tasktrust.list_trusted(tmp_path) == []

    tasktrust.clear_trust(tmp_path)
    assert tasktrust.trust_file(tmp_path).is_file()
    assert tasktrust.load_trust(tmp_path) == {
        "version": 1, "allow": [], "deny": [], "policy": "ask",
    }


def test_list_trusted_on_corrupt_store(tmp_path: Path) -> None:
    path = tasktrust.trust_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{corrupt", encoding="utf-8")
    assert tasktrust.list_trusted(tmp_path) == []


def test_check_task_coerces_non_string_command(tmp_path: Path) -> None:
    assert tasktrust.check_task(12345, tmp_path,
                                config={"task_policy": "always"}) is True


def test_check_task_denies_on_garbage_answer(monkeypatch: pytest.MonkeyPatch,
                                             tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _prompt="": "maybe")
    with pytest.raises(TaskDenied, match="denied by user"):
        tasktrust.check_task("echo garbage", tmp_path)
    assert tasktrust.load_trust(tmp_path)["deny"][0]["command"] == "echo garbage"
