"""Full line + branch coverage tests for winget_handler.py and share.py.

Every server binds to 127.0.0.1 on an ephemeral port. Network-facing helpers
(sockets, urlopen, subprocess) are simulated with monkeypatch so nothing here
touches the network or launches an installer.
"""
from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nupm import share
from nupm.guard import SecurityError
from nupm.handlers.winget_handler import WingetHandler
from nupm.manifest import SemVer
from nupm.resolver import ResolvedNode

# =========================================================================== #
# share fixtures / helpers                                                      #
# =========================================================================== #


@pytest.fixture
def share_server(tmp_path: Path):
    """Factory that starts loopback servers and stops them in teardown."""
    running: list[tuple[Any, Any]] = []

    def start(
        *,
        root: Path | None = None,
        token: str = "",
        allow_upload: bool = False,
        max_upload_bytes: int = share.DEFAULT_MAX_UPLOAD_BYTES,
        csrf_token: str | None = None,
    ) -> tuple[str, Path]:
        root_path = root if root is not None else tmp_path / "share"
        server, thread, port = share._start_background(
            root_path,
            host="127.0.0.1",
            port=0,
            token=token,
            allow_upload=allow_upload,
            max_upload_bytes=max_upload_bytes,
            csrf_token=csrf_token,
        )
        running.append((server, thread))
        return f"127.0.0.1:{port}", root_path

    yield start

    for server, thread in running:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive()


def _raw_request(port: int, request_line: str, headers: dict[str, str],
                 body: bytes = b"", *, half_close: bool = True) -> bytes:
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
# winget_handler: install pipeline                                              #
# =========================================================================== #


def _winget_node(source: str = "", options: dict[str, Any] | None = None,
                 name: str = "demo", version: str = "1.0.0",
                 checksum: str = "abc123") -> ResolvedNode:
    return ResolvedNode(
        name=name,
        version=SemVer.parse(version),
        kind="winget",
        source=source,
        checksum=checksum,
        options=options or {},
    )


def _fake_cache(cached: Any) -> Any:
    return SimpleNamespace(get=lambda *_a, **_k: cached)


def test_winget_kind_property() -> None:
    assert WingetHandler().kind == "winget"


def test_winget_install_cached_file_non_windows(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    installer = tmp_path / "cache" / "demo-setup.exe"
    installer.parent.mkdir()
    installer.write_bytes(b"installer")
    cached = SimpleNamespace(path=installer)
    node = _winget_node()
    handler = WingetHandler()

    store = handler.install(node, tmp_path / "proj", _fake_cache(cached))

    assert store == (tmp_path / "proj" / ".novium" / "packages"
                     / "demo" / "1.0.0").resolve()
    assert (store / "demo-setup.exe").read_bytes() == b"installer"
    meta = json.loads((store / ".novium-package.json").read_text(encoding="utf-8"))
    assert meta["name"] == "demo"
    assert meta["winget_id"] == ""
    out = capsys.readouterr().out
    assert "Windows winget package" in out
    assert "not executed on linux" in out


def test_winget_install_cached_file_windows_existing_target_success(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    installer = tmp_path / "cache" / "demo-setup.exe"
    installer.parent.mkdir()
    installer.write_bytes(b"installer")
    cached = SimpleNamespace(path=installer)
    node = _winget_node(options={"winget_type": "msi", "winget_id": "Vendor.Demo"})
    project = tmp_path / "proj"
    store_dir = project / ".novium" / "packages" / "demo" / "1.0.0"
    store_dir.mkdir(parents=True)
    # Pre-existing destination forces the target.exists() skip-copy branch.
    (store_dir / "demo-setup.exe").write_bytes(b"old")

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        calls.append(argv)
        assert kwargs["capture_output"] is True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    handler = WingetHandler()
    store = handler.install(node, project, _fake_cache(cached))

    assert store == store_dir.resolve()
    assert (store_dir / "demo-setup.exe").read_bytes() == b"old"
    assert calls == [[str(store / "demo-setup.exe"), "/qn"]]
    assert "installed demo-setup.exe" in capsys.readouterr().out


def test_winget_install_copy_failure_falls_back_to_cache(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    installer = tmp_path / "cache" / "demo.exe"
    installer.parent.mkdir()
    installer.write_bytes(b"installer")
    cached = SimpleNamespace(path=installer)
    handler = WingetHandler()

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("copy failed")

    monkeypatch.setattr("shutil.copy2", boom)
    store = handler.install(_winget_node(), tmp_path / "proj", _fake_cache(cached))
    assert not (store / "demo.exe").exists()


def test_winget_install_cached_dir_picks_installer(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    cached_dir = tmp_path / "cache" / "dir"
    cached_dir.mkdir(parents=True)
    (cached_dir / "readme.txt").write_text("notes", encoding="utf-8")
    (cached_dir / "app.msix").write_bytes(b"msix")
    cached = SimpleNamespace(path=cached_dir)
    store = WingetHandler().install(
        _winget_node(), tmp_path / "proj", _fake_cache(cached))
    assert (store / "app.msix").read_bytes() == b"msix"


def test_winget_install_cached_dir_empty_uses_local_source(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    cached_dir = tmp_path / "cache" / "dir"
    cached_dir.mkdir(parents=True)
    (cached_dir / "only.txt").write_text("x", encoding="utf-8")
    local = tmp_path / "local" / "fallback.exe"
    local.parent.mkdir()
    local.write_bytes(b"local")
    cached = SimpleNamespace(path=cached_dir)
    store = WingetHandler().install(
        _winget_node(source=str(local)),
        tmp_path / "proj",
        _fake_cache(cached),
    )
    assert (store / "fallback.exe").read_bytes() == b"local"


def test_winget_install_missing_artifact_warns(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = WingetHandler().install(
        _winget_node(source=""), tmp_path / "proj", _fake_cache(None))
    assert store.is_dir()
    assert "no installer artifact found for demo" in capsys.readouterr().out


# =========================================================================== #
# winget_handler: _run_silent branches                                         #
# =========================================================================== #


def test_run_silent_success_with_3010_stops_after_first_switch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: Any) -> Any:
        calls.append(argv)
        return SimpleNamespace(returncode=3010, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    installer = tmp_path / "setup.exe"
    WingetHandler()._run_silent(installer, "exe")
    assert len(calls) == 1
    assert calls[0][1] == "/S"
    assert "silent switch: /S" in capsys.readouterr().out


def test_run_silent_exhausts_switches_and_warns(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: Any) -> Any:
        calls.append(argv)
        return SimpleNamespace(returncode=1, stdout="", stderr="bad thing")

    monkeypatch.setattr(subprocess, "run", fake_run)
    installer = tmp_path / "setup.msi"
    WingetHandler()._run_silent(installer, "msi")
    assert len(calls) == 2
    err = capsys.readouterr().err
    assert "silent install of setup.msi failed" in err
    assert "exit 1: bad thing" in err


def test_run_silent_stdout_fallback_when_stderr_empty(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(
        subprocess, "run",
        lambda *_a, **_k: SimpleNamespace(returncode=2, stdout=" out ", stderr=""))
    WingetHandler()._run_silent(tmp_path / "x.exe", "unknown")
    assert "exit 2: out" in capsys.readouterr().err


def test_run_silent_filenotfound_breaks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", boom)
    WingetHandler()._run_silent(tmp_path / "x.exe", "exe")
    assert "installer not executable" in capsys.readouterr().err


def test_run_silent_timeout_breaks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="x", timeout=1)

    monkeypatch.setattr(subprocess, "run", boom)
    WingetHandler()._run_silent(tmp_path / "x.exe", "exe")
    assert "installer timed out" in capsys.readouterr().err


def test_run_silent_oserror_breaks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("denied")

    monkeypatch.setattr(subprocess, "run", boom)
    WingetHandler()._run_silent(tmp_path / "x.exe", "exe")
    assert "denied" in capsys.readouterr().err


def test_run_silent_msix_empty_switches_no_warning(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    WingetHandler()._run_silent(tmp_path / "x.msix", "msix")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_winget_post_install_is_noop(tmp_path: Path) -> None:
    assert WingetHandler().post_install(tmp_path, []) is None


# =========================================================================== #
# share: parsing helpers                                                        #
# =========================================================================== #


def test_share_parse_peer_forms() -> None:
    assert share.parse_peer("localhost") == ("localhost", 8901)
    assert share.parse_peer("localhost:9000") == ("localhost", 9000)
    assert share.parse_peer("  example.test:1  ") == ("example.test", 1)
    assert share.parse_peer("host", 1234) == ("host", 1234)
    assert share.parse_peer("[::1]") == ("::1", 8901)
    assert share.parse_peer("[::1]:9000") == ("::1", 9000)
    assert share.parse_peer("::1", 7777) == ("::1", 7777)
    assert share.parse_peer("2001:db8::1", 1234) == ("2001:db8::1", 1234)


@pytest.mark.parametrize("peer", [
    "", "host:", ":9000", "host:0", "host:65536", "host:abc", "[::1",
    "[::1]x", "[]:8901", "[::1]:abc", "[::1]:", "[::1]:0", "[::1]:65536",
    "[]", "[abcd]:70000",
])
def test_share_parse_peer_rejects(peer: str) -> None:
    with pytest.raises(ValueError):
        share.parse_peer(peer)


@pytest.mark.parametrize("bad", [0, -1, 65536, 70000])
def test_share_parse_peer_validates_default_port(bad: int) -> None:
    with pytest.raises(ValueError):
        share.parse_peer("host", bad)
    with pytest.raises(ValueError):
        share.base_url("host", bad)


def test_share_base_url_brackets_ipv6() -> None:
    assert share.base_url("host:9000") == "http://host:9000"
    assert share.base_url("[::1]:9000") == "http://[::1]:9000"
    assert share.base_url("::1") == "http://[::1]:8901"


def test_share_eq_unicode_and_surrogates() -> None:
    assert share._eq("café", "café") is True
    assert share._eq("café", "cafe") is False
    assert share._eq("\ud800", "\ud800") is True
    assert share._eq("\ud800", "\udc00") is True


@pytest.mark.parametrize("name", [
    "", ".", "..", "a\x00b", "a\x7fb", "/abs", "\\abs", "C:evil",
    "C:\\evil", "a/b", "a\\b", "a:b", "z:drive",
])
def test_share_validate_name_syntax_rejects(name: str) -> None:
    with pytest.raises(ValueError):
        share._validate_name_syntax(name)


def test_share_validate_name_syntax_accepts() -> None:
    assert share._validate_name_syntax("café 文件.txt") == "café 文件.txt"
    assert share._validate_name_syntax(" spaced name .txt ") == " spaced name .txt "
    # Single-character drive-like names are not absolute paths.
    assert share._validate_name_syntax("a1") == "a1"


def test_share_resolve_name_success(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    assert share._resolve_name(root, "file.txt") == (root / "file.txt").resolve()


def test_share_resolve_name_rejects_nested(monkeypatch: pytest.MonkeyPatch,
                                           tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()

    def nested(*_args: Any) -> Path:
        return root / "nested" / "x"

    monkeypatch.setattr(share, "safe_resolve", nested)
    with pytest.raises(ValueError, match="not a direct child"):
        share._resolve_name(root, "x")


def test_share_resolve_name_wraps_security_error(monkeypatch: pytest.MonkeyPatch,
                                                  tmp_path: Path) -> None:
    def reject(*_args: Any) -> Path:
        raise SecurityError("nope")

    monkeypatch.setattr(share, "safe_resolve", reject)
    with pytest.raises(ValueError, match="nope"):
        share._resolve_name(tmp_path, "x")


def test_share_log_message_is_noop() -> None:
    assert share._ShareHandler.log_message(None, "anything") is None


# =========================================================================== #
# share: handler-level fake tests (auth / rate-limit / csrf branches)          #
# =========================================================================== #


class _FakeHandler:
    """Minimal object for calling unbound _ShareHandler methods."""

    def __init__(self, **overrides: Any) -> None:
        self.command = "GET"
        self.path = "/index.json"
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[int, dict[str, Any]]] = []
        self.remote_address: Any = ("127.0.0.1", 1234)
        self.headers_raise = False
        self.config = SimpleNamespace(
            token="",
            root=Path("."),
            spam_protection=SimpleNamespace(
                check_request=lambda key, is_upload=False: (True, "")),
            csrf_token=None,
        )
        for key, value in overrides.items():
            setattr(self, key, value)

    @property
    def client_address(self) -> Any:
        if self.headers_raise:
            raise RuntimeError("no peer")
        return self.remote_address

    def _config(self) -> Any:
        return self.config

    def _client_key(self) -> str:
        return "ip:127.0.0.1"

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        self.calls.append((status, payload))

    def _authorized(self) -> bool:
        return True

    def _rate_limited(self, *, is_upload: bool = False) -> bool:
        return False

    def _csrf_valid(self) -> bool:
        return True

    def _dispatch(self, *, head: bool) -> None:
        self.calls.append((-1, {"head": head}))  # type: ignore[arg-type]

    def _serve_upload(self) -> None:
        self.calls.append((-2, {}))  # type: ignore[arg-type]

    def _drain_body(self, limit: int) -> None:
        self.calls.append((-3, {"limit": limit}))  # type: ignore[arg-type]

    # Bind the real helper so rejection-path tests exercise the drain logic.
    _drain_request_body = share._ShareHandler._drain_request_body


def test_share_client_key_handles_broken_client_address() -> None:
    handler = _FakeHandler(headers_raise=True)
    assert share._ShareHandler._client_key(handler) == "ip:unknown"


def test_share_client_key_uses_remote_address() -> None:
    handler = _FakeHandler()
    assert share._ShareHandler._client_key(handler) == "ip:127.0.0.1"


def test_share_rate_limited_sends_429() -> None:
    handler = _FakeHandler(
        config=SimpleNamespace(
            token="tok",
            root=Path("."),
            spam_protection=SimpleNamespace(
                check_request=lambda key, is_upload=False: (False, "too fast")),
            csrf_token=None,
        ),
    )
    assert share._ShareHandler._rate_limited(handler, is_upload=True) is True
    assert handler.calls == [(429, {"error": "rate limited", "reason": "too fast"})]


def test_share_rate_limited_drains_post_body() -> None:
    handler = _FakeHandler(
        command="POST",
        headers={"Content-Length": "5"},
        config=SimpleNamespace(
            token="tok",
            root=Path("."),
            spam_protection=SimpleNamespace(
                check_request=lambda key, is_upload=False: (False, "too fast")),
            csrf_token=None,
        ),
    )
    assert share._ShareHandler._rate_limited(handler, is_upload=True) is True
    assert handler.calls == [
        (-3, {"limit": 5}),
        (429, {"error": "rate limited", "reason": "too fast"}),
    ]


def test_share_rate_limited_allows_when_token_absent() -> None:
    handler = _FakeHandler()
    assert share._ShareHandler._rate_limited(handler) is False


def test_share_csrf_valid_sends_403() -> None:
    handler = _FakeHandler(
        command="POST",
        headers={},
        config=SimpleNamespace(
            token="", root=Path("."),
            spam_protection=SimpleNamespace(
                check_request=lambda key, is_upload=False: (True, "")),
            csrf_token="expected",
        ),
    )
    assert share._ShareHandler._csrf_valid(handler) is False
    assert handler.calls == [
        (-3, {"limit": 0}),
        (403, {"error": "csrf validation failed", "reason": "missing CSRF token"})
    ]


def test_share_csrf_valid_true_when_no_session_token() -> None:
    handler = _FakeHandler(command="POST")
    assert share._ShareHandler._csrf_valid(handler) is True


def test_share_do_get_rate_limited_returns() -> None:
    handler = _FakeHandler()
    handler._rate_limited = lambda *, is_upload=False: True  # type: ignore[method-assign]
    share._ShareHandler.do_GET(handler)
    assert handler.calls == []


def test_share_do_get_unauthorized_returns() -> None:
    handler = _FakeHandler()
    handler._authorized = lambda: False  # type: ignore[method-assign]
    share._ShareHandler.do_GET(handler)
    assert handler.calls == []


def test_share_do_get_dispatches() -> None:
    handler = _FakeHandler()
    share._ShareHandler.do_GET(handler)
    assert handler.calls == [(-1, {"head": False})]


def test_share_do_head_unauthorized_returns() -> None:
    handler = _FakeHandler(command="HEAD")
    handler._authorized = lambda: False  # type: ignore[method-assign]
    share._ShareHandler.do_HEAD(handler)
    assert handler.calls == []


def test_share_do_head_rate_limited_returns() -> None:
    handler = _FakeHandler(command="HEAD")
    handler._rate_limited = lambda *, is_upload=False: True  # type: ignore[method-assign]
    share._ShareHandler.do_HEAD(handler)
    assert handler.calls == []


def test_share_do_head_dispatches() -> None:
    handler = _FakeHandler(command="HEAD")
    share._ShareHandler.do_HEAD(handler)
    assert handler.calls == [(-1, {"head": True})]


def test_share_do_post_unauthorized_returns() -> None:
    handler = _FakeHandler(command="POST")
    handler._authorized = lambda: False  # type: ignore[method-assign]
    share._ShareHandler.do_POST(handler)
    assert handler.calls == []


def test_share_do_post_rate_limited_returns() -> None:
    handler = _FakeHandler(command="POST", path="/upload")
    handler._rate_limited = lambda *, is_upload=False: True  # type: ignore[method-assign]
    share._ShareHandler.do_POST(handler)
    assert handler.calls == []


def test_share_do_post_csrf_invalid_returns() -> None:
    handler = _FakeHandler(command="POST", path="/upload")
    handler._csrf_valid = lambda: False  # type: ignore[method-assign]
    share._ShareHandler.do_POST(handler)
    assert handler.calls == []


def test_share_do_post_unknown_route_drains_and_404s() -> None:
    handler = _FakeHandler(
        command="POST", path="/nope",
        headers={"Content-Length": "5"},
    )
    share._ShareHandler.do_POST(handler)
    assert (-3, {"limit": 5}) in handler.calls
    assert handler.calls[-1] == (404, {"error": "not found"})


def test_share_do_post_unknown_route_bad_length_is_suppressed() -> None:
    handler = _FakeHandler(
        command="POST", path="/nope",
        headers={"Content-Length": "not-a-number"},
    )
    share._ShareHandler.do_POST(handler)
    assert handler.calls == [(404, {"error": "not found"})]


def test_share_dispatch_unauthorized_returns() -> None:
    handler = _FakeHandler()
    handler._authorized = lambda: False  # type: ignore[method-assign]
    share._ShareHandler._dispatch(handler, head=False)
    assert handler.calls == []


def test_share_send_json_head_skips_body() -> None:
    sent: list[Any] = []

    class FakeSelf:
        command = "HEAD"

        def send_response(self, status: int) -> None:
            sent.append(("status", status))

        def send_header(self, key: str, value: str) -> None:
            sent.append(("header", key, value))

        def end_headers(self) -> None:
            sent.append(("end",))

    share._ShareHandler._send_json(FakeSelf(), 200, {"ok": True})
    assert ("status", 200) in sent
    assert not any(item[0] == "write" for item in sent)


# =========================================================================== #
# share: real loopback server paths                                             #
# =========================================================================== #


def test_share_list_files_sorted_direct(share_server, tmp_path: Path) -> None:
    peer, root = share_server()
    (root / "b.txt").write_bytes(b"bee")
    (root / "a.txt").write_bytes(b"aye")
    (root / "sub").mkdir()
    (root / "sub" / "nested.txt").write_bytes(b"nested")
    (tmp_path / "outside.txt").write_bytes(b"outside")

    files = share.list_files(peer, timeout=5)
    assert [item["name"] for item in files] == ["a.txt", "b.txt"]
    assert all(set(item) == {"name", "size", "mtime"} for item in files)
    assert files[0]["size"] == 3
    with urllib.request.urlopen(f"http://{peer}/index.json", timeout=5) as response:
        payload = json.load(response)
    assert Path(payload["root"]) == root.resolve()


def test_share_index_scandir_failure_500(share_server) -> None:
    peer, root = share_server()
    root.rmdir()
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"http://{peer}/index.json", timeout=5)
    assert exc.value.code == 500
    assert json.loads(exc.value.read()) == {"error": "cannot read root"}


def test_share_index_skips_entry_oserror(share_server,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    peer, root = share_server()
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

    monkeypatch.setattr(
        share.os, "scandir",
        lambda path: [FakeEntry("bad.txt", True), FakeEntry("good.txt", False)])
    files = share.list_files(peer, timeout=5)
    assert [item["name"] for item in files] == ["good.txt"]


def test_share_pull_file_streams_and_sha(share_server, tmp_path: Path) -> None:
    peer, root = share_server()
    payload = b"x" * 200_000
    (root / "big.bin").write_bytes(payload)
    dest = tmp_path / "downloads" / "deep" / "big.bin"
    digest = hashlib.sha256(payload).hexdigest()

    result = share.pull_file(peer, "big.bin", dest,
                             expected_sha256=digest.upper(), timeout=5)
    assert result == dest
    assert dest.read_bytes() == payload
    assert not list(dest.parent.glob(".nupm-pull-*"))


def test_share_pull_checksum_mismatch(share_server, tmp_path: Path) -> None:
    peer, root = share_server()
    (root / "sum.txt").write_bytes(b"trusted bytes")
    with pytest.raises(ValueError, match="sha256 mismatch"):
        share.pull_file(peer, "sum.txt", tmp_path / "bad.txt",
                        expected_sha256="0" * 64, timeout=5)
    assert not (tmp_path / "bad.txt").exists()
    assert not list(tmp_path.glob(".nupm-pull-*"))


def test_share_pull_rejects_unsafe_names(share_server, tmp_path: Path) -> None:
    peer, _root = share_server()
    for bad in ("../secret.txt", "/etc/passwd", "sub/../secret.txt", "..", "",
                "C:\\evil.txt", "a/b.txt", "x\x00y"):
        with pytest.raises(ValueError):
            share.pull_file(peer, bad, tmp_path / "out.bin", timeout=5)
    assert not (tmp_path / "out.bin").exists()


def test_share_head_file_and_json(share_server) -> None:
    peer, root = share_server()
    (root / "f.txt").write_bytes(b"abcdef")

    request = urllib.request.Request(f"http://{peer}/files/f.txt", method="HEAD")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        assert response.headers.get("Content-Length") == "6"
        assert response.read() == b""

    request = urllib.request.Request(f"http://{peer}/index.json", method="HEAD")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        assert response.read() == b""


def test_share_unknown_route_and_missing_file_404(share_server,
                                                  tmp_path: Path) -> None:
    peer, _root = share_server()
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"http://{peer}/secret", timeout=5)
    assert exc.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.pull_file(peer, "missing.bin", tmp_path / "none.bin", timeout=5)
    assert exc.value.code == 404


def test_share_server_rejects_encoded_traversal(share_server,
                                                tmp_path: Path) -> None:
    peer, _root = share_server()
    (tmp_path / "secret.txt").write_bytes(b"do-not-leak")
    for encoded in ("..%2Fsecret.txt", "%2e%2e%2fsecret.txt",
                    "%2Fetc%2Fpasswd", "..%5Csecret.txt"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://{peer}/files/{encoded}", timeout=5)
        assert exc.value.code in (400, 404)
        assert b"do-not-leak" not in exc.value.read()


def test_share_upload_roundtrip(share_server, tmp_path: Path) -> None:
    peer, root = share_server(allow_upload=True)
    source = tmp_path / "source.txt"
    source.write_bytes(b"uploaded payload")
    reply = share.push_file(peer, source, timeout=5)
    assert reply == {"ok": True, "name": "source.txt", "size": 16}
    assert (root / "source.txt").read_bytes() == b"uploaded payload"
    got = tmp_path / "got.txt"
    share.pull_file(peer, "source.txt", got, timeout=5)
    assert got.read_bytes() == source.read_bytes()


def test_share_upload_disabled_403(share_server, tmp_path: Path) -> None:
    peer, root = share_server()
    source = tmp_path / "x.txt"
    source.write_bytes(b"x")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 403
    assert not (root / "x.txt").exists()


def test_share_upload_without_content_length_411(share_server) -> None:
    peer, _root = share_server(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(port, "POST /upload HTTP/1.1", {"X-Nupm-Name": "f.txt"})
    assert b"411" in response.split(b"\r\n", 1)[0]
    assert b"content length required" in response


def test_share_upload_invalid_content_length_400(share_server) -> None:
    peer, _root = share_server(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(
        port, "POST /upload HTTP/1.1",
        {"Content-Length": "abc", "X-Nupm-Name": "f.txt"}, b"data")
    assert b"400" in response.split(b"\r\n", 1)[0]
    assert b"invalid content length" in response


def test_share_upload_size_cap_413_and_exact(share_server, tmp_path: Path) -> None:
    peer, root = share_server(allow_upload=True, max_upload_bytes=4)
    source = tmp_path / "big.bin"
    source.write_bytes(b"12345")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 413
    assert not (root / "big.bin").exists()
    source.write_bytes(b"1234")
    assert share.push_file(peer, source, timeout=5)["size"] == 4


def test_share_upload_unsafe_name_400(share_server, tmp_path: Path) -> None:
    peer, root = share_server(allow_upload=True)
    escape = tmp_path / "escape.txt"
    request = urllib.request.Request(
        f"http://{peer}/upload", data=b"evil", method="POST",
        headers={"X-Nupm-Name": "../escape.txt"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 400
    assert not escape.exists()
    assert not (root / "escape.txt").exists()


def test_share_upload_incomplete_body_400(share_server) -> None:
    peer, _root = share_server(allow_upload=True)
    port = int(peer.rpartition(":")[2])
    response = _raw_request(
        port, "POST /upload HTTP/1.1",
        {"Content-Length": "100", "X-Nupm-Name": "f.txt"}, b"short")
    assert b"400" in response.split(b"\r\n", 1)[0]
    assert b"incomplete body" in response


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


def test_share_drain_body_paths() -> None:
    share._ShareHandler._drain_body(
        SimpleNamespace(rfile=_FakeRfile(OSError("boom"))), 100)
    empty = _FakeRfile(b"")
    share._ShareHandler._drain_body(SimpleNamespace(rfile=empty), 100)
    assert empty.reads == [100]
    many = _FakeRfile([b"a" * 10, b"b" * 10, b""])
    share._ShareHandler._drain_body(SimpleNamespace(rfile=many), 1 << 20)
    assert len(many.reads) == 3


def test_share_upload_read_oserror_400(tmp_path: Path) -> None:
    calls: list[tuple[int, dict[str, Any]]] = []

    class Handler:
        command = "POST"
        headers = {"Content-Length": "5", "X-Nupm-Name": "f.txt"}
        rfile = _FakeRfile(OSError("read failed"))

        def _config(self) -> Any:
            return SimpleNamespace(root=tmp_path, allow_upload=True,
                                   max_upload_bytes=100)

        def _drain_body(self, limit: int) -> None:
            return None

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            calls.append((status, payload))

    share._ShareHandler._serve_upload(Handler())
    assert calls == [(400, {"error": "failed to read body"})]


def test_share_upload_mkstemp_failure_500(share_server,
                                         monkeypatch: pytest.MonkeyPatch,
                                         tmp_path: Path) -> None:
    peer, _root = share_server(allow_upload=True)

    def no_mkstemp(*_a: Any, **_k: Any) -> Any:
        raise OSError("no space")

    monkeypatch.setattr(share.tempfile, "mkstemp", no_mkstemp)
    source = tmp_path / "src.txt"
    source.write_bytes(b"data")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 500
    assert json.loads(exc.value.read()) == {"error": "cannot store upload"}


def test_share_upload_replace_failure_cleans_temp(
        share_server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    peer, root = share_server(allow_upload=True)
    real_replace = share.os.replace

    def bad_replace(*_a: Any, **_k: Any) -> Any:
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


def test_share_token_auth_paths(share_server, tmp_path: Path) -> None:
    token = "s3cr3t-token"
    peer, root = share_server(token=token, allow_upload=True)
    (root / "f.txt").write_bytes(b"data")
    source = tmp_path / "src.txt"
    source.write_bytes(b"new")

    assert share.list_files(peer, token=token, timeout=5)
    assert share.pull_file(peer, "f.txt", tmp_path / "ok.txt", token=token,
                           timeout=5).read_bytes() == b"data"
    assert share.push_file(peer, source, token=token, timeout=5)["ok"] is True

    for bad in ("", "wrong-token"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            share.list_files(peer, token=bad, timeout=5)
        assert exc.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as exc:
            share.pull_file(peer, "f.txt", tmp_path / "denied.txt",
                            token=bad, timeout=5)
        assert exc.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as exc:
            share.push_file(peer, source, token=bad, timeout=5)
        assert exc.value.code == 401


def test_share_unicode_token(share_server) -> None:
    token = "sécret-ü"
    peer, root = share_server(token=token)
    (root / "f.txt").write_bytes(b"data")
    assert share.list_files(peer, token=token, timeout=5)[0]["name"] == "f.txt"
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.list_files(peer, token="wrong", timeout=5)
    assert exc.value.code == 401


def test_share_csrf_http_enforcement(share_server) -> None:
    peer, _root = share_server(allow_upload=True, csrf_token="csrf-123")
    request = urllib.request.Request(
        f"http://{peer}/upload", data=b"x", method="POST",
        headers={"X-Nupm-Name": "f.txt"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 403


def test_share_push_rejects_unsafe_local_name_and_missing(
        share_server, tmp_path: Path) -> None:
    peer, _root = share_server(allow_upload=True)
    with pytest.raises(ValueError):
        share.push_file(peer, tmp_path / "..", timeout=5)
    with pytest.raises(ValueError, match="not a regular file"):
        share.push_file(peer, tmp_path / "missing.txt")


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


def test_share_list_files_rejects_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        share, "_request",
        lambda *_a, **_k: _FakeResponse(b'{"files": "oops"}'))
    with pytest.raises(ValueError, match="files is not a list"):
        share.list_files("127.0.0.1:1")


def test_share_list_files_empty_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        share, "_request", lambda *_a, **_k: _FakeResponse(b'{"root": "x"}'))
    assert share.list_files("127.0.0.1:1") == []


def test_share_pull_truncated_and_no_content_length(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    response = _FakeResponse(b"", headers={"Content-Length": "99"},
                             chunks=[b"abc", b""])
    monkeypatch.setattr(share, "_request", lambda *_a, **_k: response)
    with pytest.raises(ValueError, match="truncated response"):
        share.pull_file("127.0.0.1:1", "f.txt", tmp_path / "got.txt")
    assert not (tmp_path / "got.txt").exists()
    assert not list(tmp_path.glob(".nupm-pull-*"))

    # No Content-Length header: declared is None, so no length check.
    response2 = _FakeResponse(b"", headers={}, chunks=[b"abc", b""])
    monkeypatch.setattr(share, "_request", lambda *_a, **_k: response2)
    dest = share.pull_file("127.0.0.1:1", "f.txt", tmp_path / "ok.txt")
    assert dest.read_bytes() == b"abc"


def test_share_push_rejects_malformed_reply(monkeypatch: pytest.MonkeyPatch,
                                            tmp_path: Path) -> None:
    source = tmp_path / "s.txt"
    source.write_bytes(b"data")
    monkeypatch.setattr(share, "_request", lambda *_a, **_k: _FakeResponse(b"[1,2]"))
    with pytest.raises(ValueError, match="malformed upload response"):
        share.push_file("127.0.0.1:1", source)


def test_share_make_server_rejects_negative_cap(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        share._make_server(tmp_path, host="127.0.0.1", port=0, token="",
                           allow_upload=False, max_upload_bytes=-1)


# =========================================================================== #
# share: start_server / UPnP                                                    #
# =========================================================================== #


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
def test_share_start_server_cleanup(monkeypatch: pytest.MonkeyPatch,
                                    tmp_path: Path,
                                    capsys: pytest.CaptureFixture[str],
                                    interrupt: bool) -> None:
    server = _FakeServer(tmp_path, interrupt=interrupt)
    monkeypatch.setattr(share, "_make_server", lambda *_a, **_k: server)
    share.start_server(tmp_path, host="127.0.0.1", port=0, token="t",
                       allow_upload=True)
    assert server.calls == ["serve", "shutdown", "close"]
    out = capsys.readouterr().out
    assert "serving" in out and "upload=on" in out and "auth=on" in out


class _FakeUDPSocket:
    def __init__(self, payload: bytes = b"", *, error: bool = False) -> None:
        self.payload = payload
        self.error = error
        self.sent: Any = None

    def __enter__(self) -> _FakeUDPSocket:
        return self

    def __exit__(self, *_a: Any) -> bool:
        return False

    def settimeout(self, timeout: float) -> None:
        return None

    def sendto(self, data: bytes, addr: Any) -> None:
        self.sent = (data, addr)
        if self.error:
            raise OSError("no route")

    def recvfrom(self, _n: int) -> tuple[bytes, Any]:
        return self.payload, ("192.168.1.1", 1900)


def test_share_upnp_discover_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    good = _FakeUDPSocket(
        b"HTTP/1.1 200 OK\r\nLocation: http://192.168.1.1:5000/desc.xml\r\n\r\n")
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: good)
    assert share.upnp_discover_gateway() == "http://192.168.1.1:5000/desc.xml"
    assert good.sent and good.sent[1] == ("239.255.255.250", 1900)

    bad = _FakeUDPSocket(b"HTTP/1.1 200 OK\r\n\r\n")
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: bad)
    assert share.upnp_discover_gateway() == ""

    err = _FakeUDPSocket(error=True)
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: err)
    assert share.upnp_discover_gateway() == ""


def test_share_local_ip_success_and_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Sock:
        def __enter__(self) -> Sock:
            return self

        def __exit__(self, *_a: Any) -> bool:
            return False

        def connect(self, _addr: Any) -> None:
            return None

        def getsockname(self) -> tuple[str, int]:
            return ("192.168.1.20", 1234)

    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: Sock())
    assert share._local_ip_for("192.168.1.1") == "192.168.1.20"

    def boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("unreachable")

    monkeypatch.setattr(share.socket, "socket", boom)
    assert share._local_ip_for("192.168.1.1") == "127.0.0.1"


def test_share_soap_call_and_xml_field(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class Resp:
        def read(self) -> bytes:
            return b"<NewExternalIPAddress> 203.0.113.7 </NewExternalIPAddress>"

        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *_a: Any) -> bool:
            return False

    def fake_urlopen(req: Any, timeout: Any = None) -> Resp:
        captured["data"] = req.data.decode()
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        return Resp()

    monkeypatch.setattr(share.urllib.request, "urlopen", fake_urlopen)
    xml = share._soap_call("http://gw:5000/ctl", "GetExternalIPAddress", "", 1.5)
    assert "GetExternalIPAddress" in captured["data"]
    assert captured["url"] == "http://gw:5000/ctl"
    assert share._xml_field(xml, "NewExternalIPAddress") == "203.0.113.7"
    assert share._xml_field(xml, "Missing") == ""


def test_share_upnp_external_ip_and_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        share, "_soap_call",
        lambda *a, **k: "<NewExternalIPAddress>203.0.113.7</NewExternalIPAddress>")
    assert share.upnp_external_ip("http://gw:5000/ctl") == "203.0.113.7"

    def boom(*_a: Any, **_k: Any) -> Any:
        raise OSError("refused")

    monkeypatch.setattr(share, "_soap_call", boom)
    assert share.upnp_external_ip("http://gw:5000/ctl") == ""
    assert share.upnp_add_mapping("http://gw/x", 8901) is False
    assert share.upnp_remove_mapping("http://gw/x", 8901) is False

    calls: list[tuple[str, str]] = []

    def ok_soap(url: str, action: str, body: str, timeout: float) -> str:
        calls.append((action, body))
        return "<ok/>"

    monkeypatch.setattr(share, "_soap_call", ok_soap)
    # Empty internal_ip triggers _local_ip_for; explicit one skips it.
    monkeypatch.setattr(share, "_local_ip_for", lambda host: "10.0.0.5")
    assert share.upnp_add_mapping("http://gw/x", 8901) is True
    action, body = calls[-1]
    assert action == "AddPortMapping"
    assert "<NewInternalClient>10.0.0.5</NewInternalClient>" in body
    assert share.upnp_add_mapping("http://gw/x", 8901,
                                  internal_ip="192.168.1.50") is True
    assert "<NewInternalClient>192.168.1.50</NewInternalClient>" in calls[-1][1]
    # URL with no hostname falls back to 127.0.0.1 for gateway lookup.
    assert share.upnp_add_mapping("not-a-url", 8901) is True
    assert share.upnp_remove_mapping("http://gw/x", 8901) is True
    assert calls[-1][0] == "DeletePortMapping"


def test_share_upnp_map_port_orchestration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(share, "upnp_discover_gateway", lambda timeout=3.0: "")
    result = share.upnp_map_port(8901)
    assert result["ok"] is False and "UPnP" in result["error"]

    monkeypatch.setattr(share, "upnp_discover_gateway",
                        lambda timeout=3.0: "http://gw/ctl")
    monkeypatch.setattr(share, "upnp_add_mapping", lambda *a, **k: False)
    result = share.upnp_map_port(8901)
    assert result["ok"] is False and "refused" in result["error"]

    monkeypatch.setattr(share, "upnp_add_mapping", lambda *a, **k: True)
    monkeypatch.setattr(share, "upnp_external_ip", lambda *a, **k: "198.51.100.9")
    result = share.upnp_map_port(8901, service_url="http://gw/ctl")
    assert result["ok"] is True and result["external_ip"] == "198.51.100.9"


def test_share_start_server_upnp_active(monkeypatch: pytest.MonkeyPatch,
                                        tmp_path: Path,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    server = _FakeServer(tmp_path, interrupt=True)
    events: list[Any] = []
    monkeypatch.setattr(share, "_make_server", lambda *_a, **_k: server)
    monkeypatch.setattr(
        share, "upnp_map_port",
        lambda port: events.append(("map", port)) or {
            "ok": True, "external_ip": "", "service_url": "http://gw/"})
    monkeypatch.setattr(
        share, "upnp_remove_mapping",
        lambda url, port: events.append(("unmap", url, port)) or True)
    share.start_server(tmp_path, upnp=True)
    out = capsys.readouterr().out
    assert "UPnP mapping active" in out
    assert "<router public IP>" in out
    assert events == [("map", 4242), ("unmap", "http://gw/", 4242)]


def test_share_start_server_upnp_unavailable(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        capsys: pytest.CaptureFixture[str]) -> None:
    server = _FakeServer(tmp_path, interrupt=True)
    monkeypatch.setattr(share, "_make_server", lambda *_a, **_k: server)
    monkeypatch.setattr(
        share, "upnp_map_port",
        lambda port: {"ok": False, "error": "no gateway", "service_url": ""})
    share.start_server(tmp_path, port=8902, upnp=True)
    assert "UPnP unavailable" in capsys.readouterr().out
