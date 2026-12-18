"""Hermetic tests for the stdlib-only LAN file-sharing engine in ``nupm.share``.

Every server is bound to 127.0.0.1 on an ephemeral port via the internal
``_start_background`` helper, and every request stays on loopback. No external
network access and no shared global state is used.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from nupm import share


@pytest.fixture
def share_server(tmp_path: Path):
    """Yield a factory that starts loopback servers and stops them in teardown."""
    running: list[tuple[Any, Any]] = []

    def start(
        *,
        root: Path | None = None,
        token: str = "",
        allow_upload: bool = False,
        max_upload_bytes: int = share.DEFAULT_MAX_UPLOAD_BYTES,
    ) -> tuple[str, Path]:
        root_path = root if root is not None else tmp_path / "share"
        server, thread, port = share._start_background(
            root_path,
            host="127.0.0.1",
            port=0,
            token=token,
            allow_upload=allow_upload,
            max_upload_bytes=max_upload_bytes,
        )
        running.append((server, thread))
        return f"127.0.0.1:{port}", root_path

    yield start

    for server, thread in running:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive()


# --------------------------------------------------------------------------- #
# Parsing helpers                                                               #
# --------------------------------------------------------------------------- #


def test_parse_peer_handles_host_port_and_ipv6_forms():
    assert share.parse_peer("localhost") == ("localhost", 8901)
    assert share.parse_peer("localhost:9000") == ("localhost", 9000)
    assert share.parse_peer("  example.test:1  ") == ("example.test", 1)
    assert share.parse_peer("host", 1234) == ("host", 1234)
    assert share.parse_peer("[::1]") == ("::1", 8901)
    assert share.parse_peer("[::1]:9000") == ("::1", 9000)
    assert share.parse_peer("::1", 7777) == ("::1", 7777)


@pytest.mark.parametrize("peer", [
    "", "host:", ":9000", "host:0", "host:65536", "host:abc", "[::1", "[::1]x", "[]:8901",
])
def test_parse_peer_rejects_malformed_peers(peer):
    with pytest.raises(ValueError):
        share.parse_peer(peer)


def test_base_url_brackets_ipv6_literals():
    assert share.base_url("host:9000") == "http://host:9000"
    assert share.base_url("[::1]:9000") == "http://[::1]:9000"
    assert share.base_url("::1") == "http://[::1]:8901"


# --------------------------------------------------------------------------- #
# Index / listing                                                               #
# --------------------------------------------------------------------------- #


def test_list_files_returns_sorted_direct_regular_files(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server()
    (root / "b.txt").write_bytes(b"bee")
    (root / "a.txt").write_bytes(b"aye")
    (root / "sub").mkdir()
    (root / "sub" / "nested.txt").write_bytes(b"nested")
    (tmp_path / "outside.txt").write_bytes(b"outside")  # never in root

    files = share.list_files(peer, timeout=5)

    assert [item["name"] for item in files] == ["a.txt", "b.txt"]
    assert all(set(item) == {"name", "size", "mtime"} for item in files)
    assert files[0]["size"] == 3
    assert isinstance(files[0]["mtime"], (int, float))

    with urllib.request.urlopen(f"http://{peer}/index.json", timeout=5) as response:
        payload = json.load(response)
    assert Path(payload["root"]) == root.resolve()


def test_symlink_outside_root_is_neither_listed_nor_served(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server()
    secret = tmp_path / "outside-secret.txt"
    secret.write_bytes(b"hidden")
    try:
        (root / "link.txt").symlink_to(secret)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")

    assert share.list_files(peer, timeout=5) == []
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.pull_file(peer, "link.txt", tmp_path / "got.txt", timeout=5)
    assert exc.value.code == 400
    assert not (tmp_path / "got.txt").exists()


# --------------------------------------------------------------------------- #
# Download                                                                      #
# --------------------------------------------------------------------------- #


def test_pull_file_streams_bytes_and_creates_parent_dirs(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server()
    payload = b"x" * 200_000  # several 64 KiB chunks
    (root / "big.bin").write_bytes(payload)
    dest = tmp_path / "downloads" / "deep" / "big.bin"

    result = share.pull_file(peer, "big.bin", dest, timeout=5)

    assert result == dest
    assert dest.read_bytes() == payload
    assert not list(dest.parent.glob(".nupm-pull-*"))


def test_head_on_file_returns_length_without_body(
    share_server: Callable[..., tuple[str, Path]]
):
    peer, root = share_server()
    (root / "head.txt").write_bytes(b"abcdef")
    request = urllib.request.Request(f"http://{peer}/files/head.txt", method="HEAD")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        assert response.headers.get("Content-Length") == "6"
        assert response.read() == b""


def test_pull_file_verifies_checksum_before_publishing(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server()
    data = b"trusted bytes"
    (root / "sum.txt").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()

    good = share.pull_file(peer, "sum.txt", tmp_path / "ok.txt",
                           expected_sha256=digest, timeout=5)
    assert good.read_bytes() == data
    upper = share.pull_file(peer, "sum.txt", tmp_path / "upper.txt",
                            expected_sha256=digest.upper(), timeout=5)
    assert upper.read_bytes() == data

    with pytest.raises(ValueError, match="sha256 mismatch"):
        share.pull_file(peer, "sum.txt", tmp_path / "bad.txt",
                        expected_sha256="0" * 64, timeout=5)
    assert not (tmp_path / "bad.txt").exists()
    assert not list(tmp_path.glob(".nupm-pull-*"))


def test_pull_rejects_unsafe_names_locally(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, _root = share_server()
    (tmp_path / "secret.txt").write_bytes(b"top secret")
    for bad in ("../secret.txt", "/etc/passwd", "sub/../secret.txt", "..", "",
                "C:\\evil.txt", "a/b.txt", "x\x00y"):
        with pytest.raises(ValueError):
            share.pull_file(peer, bad, tmp_path / "out.bin", timeout=5)
    assert not (tmp_path / "out.bin").exists()


def test_server_rejects_encoded_traversal_and_absolute_names(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, _root = share_server()
    (tmp_path / "secret.txt").write_bytes(b"do-not-leak")
    for encoded in ("..%2Fsecret.txt", "%2e%2e%2fsecret.txt", "%2Fetc%2Fpasswd",
                    "..%5Csecret.txt"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://{peer}/files/{encoded}", timeout=5)
        assert exc.value.code in (400, 404)
        assert b"do-not-leak" not in exc.value.read()


def test_unknown_route_and_missing_file_return_404(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, _root = share_server()
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"http://{peer}/secret", timeout=5)
    assert exc.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.pull_file(peer, "missing.bin", tmp_path / "none.bin", timeout=5)
    assert exc.value.code == 404
    assert not (tmp_path / "none.bin").exists()


# --------------------------------------------------------------------------- #
# Upload                                                                        #
# --------------------------------------------------------------------------- #


def test_push_uploads_then_list_and_pull_roundtrip(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server(allow_upload=True)
    source = tmp_path / "source.txt"
    source.write_bytes(b"uploaded payload")

    reply = share.push_file(peer, source, timeout=5)

    assert reply == {"ok": True, "name": "source.txt", "size": 16}
    assert (root / "source.txt").read_bytes() == b"uploaded payload"
    assert any(item["name"] == "source.txt" for item in share.list_files(peer, timeout=5))
    got = tmp_path / "got.txt"
    share.pull_file(peer, "source.txt", got, timeout=5)
    assert got.read_bytes() == source.read_bytes()


def test_upload_disabled_by_default(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server()
    source = tmp_path / "x.txt"
    source.write_bytes(b"x")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 403
    assert not (root / "x.txt").exists()


def test_server_rejects_unsafe_upload_name(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server(allow_upload=True)
    escape = tmp_path / "escape.txt"
    request = urllib.request.Request(
        f"http://{peer}/upload",
        data=b"evil",
        method="POST",
        headers={"X-Nupm-Name": "../escape.txt"},
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 400
    assert not (root.parent / "escape.txt").exists()
    assert not escape.exists()


def test_upload_size_cap_is_enforced(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, root = share_server(allow_upload=True, max_upload_bytes=4)
    source = tmp_path / "big.bin"
    source.write_bytes(b"12345")
    with pytest.raises(urllib.error.HTTPError) as exc:
        share.push_file(peer, source, timeout=5)
    assert exc.value.code == 413
    assert not (root / "big.bin").exists()

    source.write_bytes(b"1234")
    assert share.push_file(peer, source, timeout=5)["size"] == 4
    assert (root / "big.bin").read_bytes() == b"1234"


def test_push_rejects_unsafe_local_name(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
    peer, _root = share_server(allow_upload=True)
    with pytest.raises(ValueError):
        share.push_file(peer, tmp_path / "..", timeout=5)


# --------------------------------------------------------------------------- #
# Token authentication                                                           #
# --------------------------------------------------------------------------- #


def test_token_auth_allows_correct_and_rejects_wrong_or_missing(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path
):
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
            share.pull_file(peer, "f.txt", tmp_path / "denied.txt", token=bad, timeout=5)
        assert exc.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as exc:
            share.push_file(peer, source, token=bad, timeout=5)
        assert exc.value.code == 401
    assert not (tmp_path / "denied.txt").exists()


def test_token_and_checksum_use_constant_time_compare(
    share_server: Callable[..., tuple[str, Path]], tmp_path: Path, monkeypatch
):
    real_compare = hmac.compare_digest
    calls: list[tuple[Any, Any]] = []

    def spy(left: Any, right: Any) -> bool:
        calls.append((left, right))
        return real_compare(left, right)

    # The constant-time comparison now lives in nupm.spam._eq (imported into
    # share); it resolves `hmac.compare_digest` via the stdlib module at call
    # time, so patch it there.
    import hmac as hmac_mod

    monkeypatch.setattr(hmac_mod, "compare_digest", spy)
    token = "tok"
    peer, root = share_server(token=token)
    data = b"abc"
    (root / "f.txt").write_bytes(data)

    share.list_files(peer, token=token, timeout=5)
    assert any(right == token.encode() for _, right in calls)
    calls.clear()

    share.pull_file(peer, "f.txt", tmp_path / "out.txt", token=token,
                    expected_sha256=hashlib.sha256(data).hexdigest(), timeout=5)
    assert any(right == hashlib.sha256(data).hexdigest().encode() for _, right in calls)
