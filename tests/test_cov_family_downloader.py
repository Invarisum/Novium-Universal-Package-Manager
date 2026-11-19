"""Coverage-focused, hermetic tests for ``family``, ``downloader`` and friends.

Everything stays local: workspace manifests live under ``tmp_path``, HTTP is
served on 127.0.0.1 ephemeral ports, and subprocess/CLI delegation is mocked.
No test reaches the network or touches a user's real state.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.server
import io
import json
import socketserver
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from nupm import downloader, family

# --------------------------------------------------------------------------- #
# family helpers                                                                #
# --------------------------------------------------------------------------- #


@pytest.fixture
def ws_root(tmp_path: Path) -> Path:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "runtime").mkdir()
    (root / "emulator").mkdir()
    (root / "novium.workspace.json").write_text(json.dumps({
        "workspace": "cov-stack",
        "version": "1.0.0",
        "members": {
            "runtime": {
                "path": "runtime", "version": "2.0.0", "role": "rt role",
                "provides": ["rt-api"],
            },
            "emulator": {"path": "emulator", "version": "3.0.0", "role": "emu role"},
        },
    }), encoding="utf-8")
    return root


def _fake_member(key: str = "runtime", name: str = "runtime",
                 provides: list[str] | None = None):
    return SimpleNamespace(
        key=key, path=Path("/w") / name, role="role", manifest=None,
        provides=provides or [],
    )


def _fake_ws(members: dict | None = None, config: dict | None = None):
    return SimpleNamespace(
        members=members or {}, config=config or {}, root=Path("/w"),
    )


def _run_main(root: Path, *args: str, dispatch=None):
    out, err = io.StringIO(), io.StringIO()
    argv = ["--stack", str(root), *args]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        if dispatch is not None:
            with mock.patch.object(family, "_dispatch", side_effect=dispatch):
                rc = family.main(argv)
        else:
            rc = family.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_resolve_member_candidate_resolve_oserror():
    ws = _fake_ws({"runtime": _fake_member()})
    with mock.patch.object(Path, "resolve", side_effect=OSError("gone")):
        assert family.resolve_member("nope", ws) is None


def test_resolve_member_skips_member_whose_resolve_fails():
    class BoomPath:
        name = "runtime"

        def resolve(self):
            raise OSError("boom")

        def __str__(self) -> str:
            return "/w/runtime"

    member = SimpleNamespace(key="runtime", path=BoomPath())
    assert family.resolve_member("nope", _fake_ws({"runtime": member})) is None


def test_version_falls_back_to_manifest_when_config_has_none():
    member = _fake_member()
    member.manifest = SimpleNamespace(version="4.5.6")
    ws = _fake_ws(config={"members": {"runtime": {}}})
    assert family._version_for(member, ws) == "4.5.6"


def test_split_extras_kind_with_and_without_value():
    flags, pos = family._split_extras(["--kind", "emulator", "--verbose", "app", "x"])
    assert flags == ["--kind", "emulator", "--verbose"]
    assert pos == ["app", "x"]
    flags, pos = family._split_extras(["--kind"])
    assert flags == ["--kind"]
    assert pos == []


def _argv_ws():
    member = _fake_member()
    ws = _fake_ws({"runtime": member}, config={"members": {"runtime": {"version": "2.0.0"}}})
    return member, ws


def test_runtime_argv_install_positional_variants():
    member, ws = _argv_ws()
    assert family._runtime_argv("install", member, ws, ["pkg@1.2"])[:4] == [
        "runtime", "install", "pkg", "1.2",
    ]
    assert family._runtime_argv("install", member, ws, ["foo", "1.0"])[:5] == [
        "runtime", "install", "foo", "1.0", str(member.path),
    ]
    assert family._runtime_argv("install", member, ws, ["a", "b", "c"])[2:5] == [
        "a", "b", "c",
    ]


def test_runtime_argv_install_kind_and_no_active():
    member, ws = _argv_ws()
    argv = family._runtime_argv("install", member, ws, ["--kind", "emulator", "--no-active"])
    assert argv == ["runtime", "install", "novium-runtime", "2.0.0",
                    str(member.path), "--kind", "emulator"]


def test_runtime_argv_use_remove_variants():
    member, ws = _argv_ws()
    assert family._runtime_argv("use", member, ws, [])[:4] == [
        "runtime", "use", "novium-runtime", "2.0.0",
    ]
    assert family._runtime_argv("remove", member, ws, ["foo", "1.0"])[2:4] == ["foo", "1.0"]
    assert family._runtime_argv("use", member, ws, ["bogus"])[2:4] == [
        "bogus", "2.0.0",
    ]
    argv = family._runtime_argv("use", member, ws, ["--kind", "emulator"])
    assert "--kind" not in argv[:4] and argv[-2:] == ["--kind", "emulator"]


def test_runtime_argv_list_falls_back():
    member, ws = _argv_ws()
    assert family._runtime_argv("list", member, ws, ["--verbose"]) == [
        "runtime", "list", "--verbose",
    ]


def test_toolchain_install_spec_unknown_member():
    assert family.toolchain_install_spec("totally-unknown", ws=_fake_ws()) is None


@pytest.mark.parametrize("code,expected", [(7, 7), (None, 0)])
def test_dispatch_converts_system_exit(code, expected):
    with mock.patch("nupm.cli.main", side_effect=SystemExit(code)):
        assert family._dispatch(["anything"]) == expected


def test_print_member_shows_provides(capsys):
    member = _fake_member(provides=["api-a", "api-b"])
    member.role = ""
    member.manifest = SimpleNamespace(version="1.0")
    ws = _fake_ws(config={"members": {"runtime": {"role": "described"}}})
    family._print_member(member, ws)
    out = capsys.readouterr().out
    assert "provides" in out and "api-a, api-b" in out
    assert "described" in out


def test_main_help_from_remainder(monkeypatch, capsys):
    parser = mock.Mock()
    parser.parse_args.return_value = SimpleNamespace(stack="", dry_run=False,
                                                     args=["--help"])
    parser.print_help.side_effect = lambda: print("HELP-OUTPUT")
    monkeypatch.setattr(family, "build_parser", lambda: parser)
    assert family.main([]) == 0
    assert "HELP-OUTPUT" in capsys.readouterr().out


def test_main_dry_run_token_and_no_tokens(ws_root):
    rc, out, _ = _run_main(ws_root, "i", "--dry-run", "runtime")
    assert rc == 0 and "nupm runtime install" in out

    rc, out, _ = _run_main(ws_root)
    assert rc == 0 and "Novium family" in out and "runtime" in out


def test_main_global_commands(ws_root):
    rc, out, _ = _run_main(ws_root, "--dry-run", "software", "list")
    assert rc == 0 and "nupm software list" in out

    calls = []

    def fake_dispatch(argv, cwd=None):
        calls.append((argv, cwd))
        return 42

    rc, _, _ = _run_main(ws_root, "toolchain", "list", dispatch=fake_dispatch)
    assert rc == 42
    assert calls and calls[0][0] == ["toolchain", "list"]


def test_main_unknown_member_and_action(ws_root):
    rc, _, err = _run_main(ws_root, "not-a-member")
    assert rc == 2 and "unknown member or action" in err

    rc, _, err = _run_main(ws_root, "runtime", "frobnicate")
    assert rc == 2 and "unknown action" in err


def test_main_workspace_action(ws_root):
    rc, out, _ = _run_main(ws_root, "--dry-run", "workspace", "status")
    assert rc == 0 and "nupm workspace status" in out

    calls = []

    def fake_dispatch(argv, cwd=None):
        calls.append((argv, cwd))
        return 17

    rc, _, _ = _run_main(ws_root, "workspace", "status", dispatch=fake_dispatch)
    assert rc == 17
    assert calls and calls[0][0] == ["workspace", "status"]


# --------------------------------------------------------------------------- #
# downloader helpers and transport error paths                                  #
# --------------------------------------------------------------------------- #


class _Handler(http.server.BaseHTTPRequestHandler):
    """Configurable loopback handler built via ``type()`` overrides in tests."""

    payload = b"x" * 64
    accept_ranges = False
    head_length: int | None = None
    head_omit_length = False
    mode = "ok"
    etag = '"cov-v1"'
    last_modified = "Wed, 21 Oct 2015 07:28:00 GMT"
    fail_ranges: set[int] | None = None

    def log_message(self, *_args):
        pass

    def _validators(self):
        self.send_header("ETag", type(self).etag)
        self.send_header("Last-Modified", type(self).last_modified)

    def do_HEAD(self):  # noqa: N802 (http.server API)
        cls = type(self)
        if cls.mode == "server_error":
            self.send_error(503, "busy")
            return
        self.send_response(200)
        self._validators()
        if cls.accept_ranges:
            self.send_header("Accept-Ranges", "bytes")
        if not cls.head_omit_length:
            length = cls.head_length if cls.head_length is not None else len(cls.payload)
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self):  # noqa: N802 (http.server API)
        cls = type(self)
        if cls.mode == "server_error":
            self.send_error(503, "busy")
            return
        data = cls.payload
        rng = self.headers.get("Range")
        if rng and cls.accept_ranges and rng.startswith("bytes="):
            if cls.mode == "range_fail":
                self.send_error(503, "range down")
                return
            first, _, last = rng[6:].partition("-")
            start = int(first)
            if cls.fail_ranges is not None and start in cls.fail_ranges:
                cls.fail_ranges.discard(start)
                self.send_error(503, "flaky range")
                return
            end = min(int(last), len(data) - 1) if last else len(data) - 1
            body = data[start:start + 32] if cls.mode == "fat_range" else data[start:end + 1]
            self.send_response(206)
            self._validators()
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self._validators()
        if cls.mode != "no_length":
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


@contextlib.contextmanager
def _serve(handler, **attrs):
    cls = type("_CovHandler", (handler,), attrs)
    server = _Server(("127.0.0.1", 0), cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_safe_redirect_strips_auth_and_tolerates_non_dict_store():
    stripper = downloader._SafeRedirect()
    request = SimpleNamespace(headers={"Authorization": "Bearer x", "X-Keep": "1"},
                              unredirected_hdrs=None)
    with mock.patch.object(urllib.request.HTTPRedirectHandler, "redirect_request",
                           return_value="REDIRECTED") as super_call:
        result = stripper.redirect_request(request, None, 302, "Found", {},
                                           "http://example.test/final")
    assert result == "REDIRECTED"
    assert "Authorization" not in request.headers
    assert request.headers["X-Keep"] == "1"
    super_call.assert_called_once()


def test_resume_offset_empty_partial_is_discarded(tmp_path: Path):
    part = tmp_path / "f.part"
    part.write_bytes(b"")
    meta = downloader._meta_path(part)
    meta.write_text(json.dumps({"url": "http://host/f", "etag": '"v"'}), encoding="utf-8")
    assert downloader._resume_offset(part, "http://host/f") == (0, "")
    assert not part.exists() and not meta.exists()


def test_parallel_download_with_progress_and_no_checksum(tmp_path: Path, monkeypatch):
    payload = bytes((i * 7) % 256 for i in range(64))
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 16)
    seen: list[tuple[int, int | None]] = []
    with _serve(_Handler, payload=payload, accept_ranges=True) as base:
        dest = tmp_path / "out.bin"
        result = downloader.download_parallel(
            f"{base}/f", dest, jobs=4, progress=lambda got, total: seen.append((got, total)),
        )
    assert dest.read_bytes() == payload
    assert result.size == len(payload)
    assert result.digest == hashlib.sha256(payload).hexdigest()
    assert seen


def test_parallel_retries_one_failed_range(tmp_path: Path, monkeypatch):
    payload = bytes((i * 3) % 256 for i in range(64))
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 16)
    with mock.patch.object(downloader.time, "sleep"), \
            _serve(_Handler, payload=payload, accept_ranges=True,
                   fail_ranges={0}) as base:
        dest = tmp_path / "out.bin"
        result = downloader.download_parallel(
            f"{base}/f", dest, jobs=4, retries=2,
            expected_hash=hashlib.sha256(payload).hexdigest(),
        )
    assert dest.read_bytes() == payload


def test_parallel_exhausted_ranges_raise(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 16)
    with mock.patch.object(downloader.time, "sleep"), \
            _serve(_Handler, payload=b"z" * 64, accept_ranges=True,
                   mode="range_fail") as base, \
            pytest.raises(downloader.DownloadError, match=r"range .* failed"):
        downloader.download_parallel(f"{base}/f", tmp_path / "out.bin",
                                     jobs=2, retries=2)


def test_parallel_cap_exceeded_during_assembly(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 16)
    with _serve(_Handler, payload=b"z" * 64, accept_ranges=True,
                mode="fat_range") as base:
        dest = tmp_path / "out.bin"
        with pytest.raises(downloader.DownloadError, match="exceeded cap"):
            downloader.download_parallel(f"{base}/f", dest, jobs=4, max_bytes=64)
    assert not dest.exists()


def test_parallel_head_over_cap_falls_back(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 4)
    with _serve(_Handler, payload=b"tiny", accept_ranges=True,
                head_length=1_000_000) as base:
        result = downloader.download_parallel(f"{base}/f", tmp_path / "out.bin",
                                              jobs=2, max_bytes=10)
    assert result.size == 4


def test_parallel_head_without_length_falls_back(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 4)
    with _serve(_Handler, payload=b"abcdefgh", accept_ranges=True,
                head_omit_length=True) as base:
        result = downloader.download_parallel(f"{base}/f", tmp_path / "out.bin", jobs=2)
    assert result.size == 8


def test_download_without_content_length(tmp_path: Path):
    payload = b"no-length-payload"
    with _serve(_Handler, payload=payload, mode="no_length") as base:
        result = downloader.download(
            f"{base}/f", tmp_path / "out.bin",
            expected_hash=hashlib.sha256(payload).hexdigest(),
        )
    assert result.size == len(payload)


def test_download_streamed_cap_enforced(tmp_path: Path):
    with _serve(_Handler, payload=b"y" * 64, mode="no_length") as base:
        dest = tmp_path / "out.bin"
        with pytest.raises(downloader.DownloadError, match="exceeded cap"):
            downloader.download(f"{base}/f", dest, max_bytes=10)
    assert not (tmp_path / "out.bin.part").exists()


def test_http_reseed_mismatch_restarts(tmp_path: Path, monkeypatch):
    payload = bytes(i % 251 for i in range(64))
    digest = hashlib.sha256(payload).hexdigest()
    with _serve(_Handler, payload=payload) as base:
        part = tmp_path / "out.bin.part"
        part.write_bytes(payload[:20])
        downloader._meta_path(part).write_text(
            json.dumps({"url": f"{base}/f", "etag": '"cov-v1"'}), encoding="utf-8",
        )
        original = downloader._reseed_hash

        def skewed(path, algorithm):
            hasher, size = original(path, algorithm)
            return hasher, size - 1

        monkeypatch.setattr(downloader, "_reseed_hash", skewed)
        result = downloader.download(f"{base}/f", tmp_path / "out.bin",
                                     expected_hash=digest)
    assert result.resumed_from == 0
    assert (tmp_path / "out.bin").read_bytes() == payload


def test_http_resume_without_if_range_header(tmp_path: Path, monkeypatch):
    payload = b"abcdefghij"
    with _serve(_Handler, payload=payload) as base:
        (tmp_path / "out.bin.part").write_bytes(b"abc")
        monkeypatch.setattr(downloader, "_resume_offset", lambda _p, _u: (3, ""))
        result = downloader.download(
            f"{base}/f", tmp_path / "out.bin",
            expected_hash=hashlib.sha256(payload).hexdigest(),
        )
    assert (tmp_path / "out.bin").read_bytes() == payload


def test_read_bytes_streamed_cap_enforced():
    with _serve(_Handler, payload=b"z" * 64, mode="no_length") as base, \
            pytest.raises(downloader.DownloadError, match="exceeded cap"):
        downloader.read_bytes(f"{base}/f", max_bytes=10)


def test_read_bytes_retries_retryable_status():
    with mock.patch.object(downloader.time, "sleep"), \
            _serve(_Handler, payload=b"ok", mode="server_error") as base, \
            pytest.raises(downloader.DownloadError):
        downloader.read_bytes(f"{base}/f", retries=2)


def test_read_bytes_retries_transient_errors():
    with mock.patch.object(downloader.time, "sleep"), \
            mock.patch.object(downloader.urllib.request, "urlopen",
                              side_effect=urllib.error.URLError("down")), \
            pytest.raises(downloader.DownloadError):
        downloader.read_bytes("http://127.0.0.1:1/f", retries=2)


def test_stream_cap_and_unsupported_scheme(tmp_path: Path):
    source = tmp_path / "in.bin"
    source.write_bytes(b"q" * 100)
    with pytest.raises(downloader.DownloadError, match="exceeded cap"):
        downloader.download_to_stream(source.as_uri(), io.BytesIO(), max_bytes=10)
    with pytest.raises(downloader.DownloadError, match="Unsupported URL scheme"):
        downloader.download_to_stream("ftp://example.test/x", io.BytesIO())


def test_download_many_with_no_items():
    assert downloader.download_many([]) == {}
