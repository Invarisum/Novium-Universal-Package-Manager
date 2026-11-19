"""Small, secure, stdlib-only LAN file sharing for NUPM.

This module exposes a minimal HTTP peer-to-peer file engine: a blocking
:func:`start_server` plus :func:`list_files`, :func:`pull_file` and
:func:`push_file` clients. There are no third-party dependencies and nothing
here reaches outside the network supplied by the caller (the test suite uses
loopback exclusively).

Security posture:

* Every served or uploaded name is funnelled through :func:`nupm.guard.safe_resolve`
  so traversal, absolute paths and symlink escapes are rejected.
* An optional shared bearer token gates every endpoint and is compared in
  constant time with :func:`hmac.compare_digest`.
* Uploads have a bounded body size (2 GiB by default) and are published
  atomically, as are downloads.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import tempfile
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from nupm.guard import SecurityError, safe_resolve

DEFAULT_PORT = 8901
DEFAULT_MAX_UPLOAD_BYTES = 2 << 30  # 2 GiB
_CHUNK = 64 << 10
_TOKEN_HEADER = "X-Nupm-Token"
_NAME_HEADER = "X-Nupm-Name"


def _eq(left: str, right: str) -> bool:
    """Constant-time comparison that tolerates non-ASCII header values."""
    return hmac.compare_digest(
        left.encode("utf-8", "replace"), right.encode("utf-8", "replace")
    )


def _parse_port(raw: str) -> int:
    if not raw.isdigit():
        raise ValueError(f"invalid port: {raw!r}")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise ValueError(f"port out of range: {port}")
    return port


def parse_peer(peer: str, default_port: int = DEFAULT_PORT) -> tuple[str, int]:
    """Parse ``host``, ``host:port`` or bracketed IPv6 ``[::1]:port``."""
    value = peer.strip()
    if not value:
        raise ValueError("empty peer")
    _parse_port(str(default_port))  # validate the caller supplied default too

    if value.startswith("["):
        close = value.find("]")
        if close < 0:
            raise ValueError(f"unterminated IPv6 literal: {peer!r}")
        host = value[1:close]
        if not host:
            raise ValueError(f"empty IPv6 literal: {peer!r}")
        rest = value[close + 1:]
        if not rest:
            return host, default_port
        if not rest.startswith(":"):
            raise ValueError(f"invalid peer: {peer!r}")
        return host, _parse_port(rest[1:])

    if value.count(":") > 1:  # bare IPv6 literal, e.g. "::1"
        return value, default_port
    if ":" in value:
        host, _, raw_port = value.rpartition(":")
        if not host:
            raise ValueError(f"missing host: {peer!r}")
        return host, _parse_port(raw_port)
    return value, default_port


def base_url(peer: str, default_port: int = DEFAULT_PORT) -> str:
    """Return the ``http://host:port`` URL for ``peer``."""
    host, port = parse_peer(peer, default_port)
    if ":" in host:  # IPv6 literals must be bracketed inside a URL netloc
        host = f"[{host}]"
    return f"http://{host}:{port}"


def _validate_name_syntax(name: str) -> str:
    """Reject names that cannot be a single, plain file directly under root."""
    if not name or name in (".", ".."):
        raise ValueError(f"invalid file name: {name!r}")
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise ValueError(f"invalid control character in name: {name!r}")
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":" and name[0].isalpha()):
        raise ValueError(f"absolute path not allowed: {name!r}")
    if "/" in name or "\\" in name or ":" in name:
        raise ValueError(f"name must be a plain file name: {name!r}")
    return name


def _resolve_name(root: Path, name: str) -> Path:
    """Return the confined, symlink-free path for ``name`` under ``root``."""
    _validate_name_syntax(name)
    try:
        resolved = safe_resolve(root, name)
    except SecurityError as exc:
        raise ValueError(str(exc)) from exc
    if resolved.parent != root.resolve():
        raise ValueError(f"not a direct child of root: {name!r}")
    return resolved


class _ShareServer(ThreadingHTTPServer):
    """Threading HTTP server carrying the per-instance share configuration."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        root: Path,
        token: str,
        allow_upload: bool,
        max_upload_bytes: int,
    ) -> None:
        self.root = root.resolve()
        self.token = token
        self.allow_upload = allow_upload
        self.max_upload_bytes = max_upload_bytes
        super().__init__(address, handler)


class _ShareHandler(BaseHTTPRequestHandler):
    """Request handler for the index, file and upload endpoints."""

    server_version = "NUPMShare/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep stdout/stderr quiet beyond the single startup line.
        return

    def _config(self) -> _ShareServer:
        return cast("_ShareServer", self.server)

    def _authorized(self) -> bool:
        token = self._config().token
        if not token:
            return True
        if _eq(self.headers.get(_TOKEN_HEADER, ""), token):
            return True
        if self.command == "POST":
            raw_length_default = self.headers.get("Content-Length", "0")
            with contextlib.suppress(ValueError):
                self._drain_body(int(raw_length_default))
        self._send_json(401, {"error": "unauthorized"})
        return False

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            with contextlib.suppress(OSError):
                self.wfile.write(body)

    def do_GET(self) -> None:
        self._dispatch(head=False)

    def do_HEAD(self) -> None:
        self._dispatch(head=True)

    def do_POST(self) -> None:
        if not self._authorized():
            return
        if urllib.parse.urlsplit(self.path).path == "/upload":
            self._serve_upload()
        else:
            raw_length_default = self.headers.get("Content-Length", "0")
            with contextlib.suppress(ValueError):
                self._drain_body(int(raw_length_default))
            self._send_json(404, {"error": "not found"})

    def _dispatch(self, *, head: bool) -> None:
        if not self._authorized():
            return
        route = urllib.parse.urlsplit(self.path).path
        if route == "/index.json":
            self._serve_index()
        elif route.startswith("/files/"):
            self._serve_file(head=head)
        else:
            self._send_json(404, {"error": "not found"})

    def _serve_index(self) -> None:
        root = self._config().root
        files: list[dict[str, Any]] = []
        try:
            entries = list(os.scandir(root))
        except OSError:
            self._send_json(500, {"error": "cannot read root"})
            return
        for entry in entries:
            try:
                if entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    files.append({
                        "name": entry.name,
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    })
            except OSError:
                continue  # a file that vanished mid-scan is simply skipped
        files.sort(key=lambda item: item["name"])
        self._send_json(200, {"files": files, "root": str(root)})

    def _serve_file(self, *, head: bool) -> None:
        raw_name = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path[len("/files/"):])
        try:
            target = _resolve_name(self._config().root, raw_name)
        except ValueError:
            self._send_json(400, {"error": "invalid file name"})
            return
        try:
            if not target.is_file():
                raise FileNotFoundError(target)
            size = target.stat().st_size
        except OSError:
            self._send_json(404, {"error": "file not found"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if head:
            return
        with contextlib.suppress(OSError), target.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                self.wfile.write(chunk)

    def _drain_body(self, limit: int) -> None:
        """Read a bounded slice of the request body so error responses arrive."""
        remaining = max(0, min(limit, 1 << 20))
        while remaining > 0:
            try:
                chunk = self.rfile.read(min(remaining, _CHUNK))
            except OSError:
                return
            if not chunk:
                return
            remaining -= len(chunk)

    def _serve_upload(self) -> None:
        config = self._config()
        if not config.allow_upload:
            raw_length_default = self.headers.get("Content-Length", "0")
            with contextlib.suppress(ValueError):
                self._drain_body(int(raw_length_default))
            self._send_json(403, {"error": "uploads disabled"})
            return
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_json(411, {"error": "content length required"})
            return
        try:
            length = int(raw_length)
        except ValueError:
            self._drain_body(1 << 20)
            self._send_json(400, {"error": "invalid content length"})
            return
        if not 0 <= length <= config.max_upload_bytes:
            # Drain a bounded slice of the body so the client can read the 413
            # instead of seeing a reset connection mid-upload.
            self._drain_body(length)
            self._send_json(413, {"error": "upload too large"})
            return
        name = self.headers.get(_NAME_HEADER, "")
        try:
            target = _resolve_name(config.root, name)
        except ValueError:
            self._drain_body(length)
            self._send_json(400, {"error": "invalid file name"})
            return

        chunks: list[bytes] = []
        remaining = length
        while remaining:
            try:
                chunk = self.rfile.read(min(remaining, _CHUNK))
            except OSError:
                self._send_json(400, {"error": "failed to read body"})
                return
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        if remaining:
            self._send_json(400, {"error": "incomplete body"})
            return

        temp_path: Path | None = None
        try:
            descriptor, temp_name = tempfile.mkstemp(prefix=".nupm-upload-", dir=config.root)
            temp_path = Path(temp_name)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(b"".join(chunks))
            os.replace(temp_path, target)
        except OSError:
            if temp_path is not None:
                with contextlib.suppress(OSError):
                    temp_path.unlink(missing_ok=True)
            self._send_json(500, {"error": "cannot store upload"})
            return
        self._send_json(200, {"ok": True, "name": name, "size": length})


def _make_server(
    root: Path | str,
    *,
    host: str,
    port: int,
    token: str,
    allow_upload: bool,
    max_upload_bytes: int,
) -> _ShareServer:
    if max_upload_bytes < 0:
        raise ValueError("max_upload_bytes must be non-negative")
    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    return _ShareServer(
        (host, port),
        _ShareHandler,
        root=root_path,
        token=token,
        allow_upload=allow_upload,
        max_upload_bytes=max_upload_bytes,
    )


def start_server(
    root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    token: str = "",
    allow_upload: bool = False,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> None:
    """Serve ``root`` over HTTP on ``host:port`` until interrupted.

    Only regular files directly under ``root`` are exposed. Pass ``token`` to
    require ``X-Nupm-Token`` on every request and ``allow_upload=True`` to
    enable ``POST /upload``.
    """
    server = _make_server(
        root, host=host, port=port, token=token,
        allow_upload=allow_upload, max_upload_bytes=max_upload_bytes,
    )
    print(
        f"nupm share: serving {server.root} at "
        f"http://{host}:{server.server_port} "
        f"(upload={'on' if allow_upload else 'off'}, auth={'on' if token else 'off'})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


def _start_background(
    root: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str = "",
    allow_upload: bool = False,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> tuple[_ShareServer, threading.Thread, int]:
    """Start a share server on a daemon thread; return ``(server, thread, port)``.

    Primarily a test helper for ephemeral-port fixtures, but kept public so
    callers that need a non-blocking server can reuse the same configuration.
    """
    server = _make_server(
        root, host=host, port=port, token=token,
        allow_upload=allow_upload, max_upload_bytes=max_upload_bytes,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="nupm-share",
        daemon=True,
    )
    thread.start()
    return server, thread, server.server_port


def _request(
    peer: str,
    route: str,
    *,
    token: str,
    timeout: float,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    merged = dict(headers or {})
    if token:
        merged[_TOKEN_HEADER] = token
    request = urllib.request.Request(
        base_url(peer) + route, data=data, headers=merged, method=method
    )
    return urllib.request.urlopen(request, timeout=timeout)


def list_files(peer: str, *, token: str = "", timeout: float = 10) -> list[dict]:
    """Return the ``files`` list from a peer's ``/index.json``."""
    with _request(peer, "/index.json", token=token, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    files = payload.get("files", [])
    if not isinstance(files, list):
        raise ValueError("malformed index: files is not a list")
    return files


def pull_file(
    peer: str,
    name: str,
    dest: Path | str,
    *,
    token: str = "",
    timeout: float = 30,
    expected_sha256: str = "",
) -> Path:
    """Stream ``name`` from ``peer`` into ``dest`` atomically.

    The destination's parent directories are created as needed. When
    ``expected_sha256`` is given the digest is verified in constant time before
    the temporary file is published (and a mismatch leaves ``dest`` untouched).
    """
    _validate_name_syntax(name)
    destination = Path(dest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=".nupm-pull-", dir=destination.parent)
    temp_path = Path(temp_name)
    digest = hashlib.sha256()
    try:
        total = 0
        with os.fdopen(descriptor, "wb") as handle, _request(
            peer,
            "/files/" + urllib.parse.quote(name, safe=""),
            token=token,
            timeout=timeout,
        ) as response:
            while chunk := response.read(_CHUNK):
                handle.write(chunk)
                digest.update(chunk)
                total += len(chunk)
            declared = response.headers.get("Content-Length")
            if declared is not None and total != int(declared):
                raise ValueError("truncated response while pulling file")
        if expected_sha256:
            actual = digest.hexdigest()
            if not _eq(actual.lower(), expected_sha256.strip().lower()):
                raise ValueError(
                    f"sha256 mismatch: expected {expected_sha256}, got {actual}"
                )
        os.replace(temp_path, destination)
        return destination
    except BaseException:
        with contextlib.suppress(OSError):
            temp_path.unlink(missing_ok=True)
        raise


def push_file(
    peer: str,
    path: Path | str,
    *,
    token: str = "",
    timeout: float = 60,
) -> dict:
    """POST the raw bytes of ``path`` to ``peer`` and return its JSON reply."""
    source = Path(path)
    name = _validate_name_syntax(source.name)
    if not source.is_file():
        raise ValueError(f"not a regular file: {source}")
    data = source.read_bytes()
    with _request(
        peer,
        "/upload",
        token=token,
        timeout=timeout,
        method="POST",
        data=data,
        headers={_NAME_HEADER: name, "Content-Type": "application/octet-stream"},
    ) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("malformed upload response")
    return payload


__all__ = [
    "DEFAULT_MAX_UPLOAD_BYTES",
    "DEFAULT_PORT",
    "base_url",
    "list_files",
    "parse_peer",
    "pull_file",
    "push_file",
    "start_server",
]
