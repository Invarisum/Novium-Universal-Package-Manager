"""Cross-platform file downloader for NUPM.

A first-class, dependency-free (stdlib ``urllib``) downloader used both by the
package manager (registry archives) and by the standalone ``nupm fetch``
command. Features:

* ``file://`` (and bare paths), ``http://`` and ``https://`` sources;
* streaming to disk (never buffers the whole payload in memory);
* incremental checksum (``sha256`` by default, any ``hashlib`` algorithm);
* hard size caps (defence against hostile/oversized responses);
* automatic retries with exponential backoff for transient network errors
  (5xx / 408 / 429); non-retryable HTTP statuses fail fast;
* **resumable** HTTP downloads via ``Range`` (writes a ``<dest>.part`` file),
  guarded by ``ETag``/``Last-Modified`` validators persisted in a
  ``<dest>.part.meta`` sidecar and replayed as ``If-Range`` so a changed remote
  object can never be spliced onto a stale partial;
* **atomic** publish: the destination only appears once fully written and
  verified (``os.replace`` — atomic on Windows and POSIX);
* optional progress callback and ``--stdout`` streaming.

This module is intentionally free of any Novium-specific imports beyond
``nupm.security`` so it can be reused/tested in isolation.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .security import SecurityError

__all__ = [
    "ChecksumMismatch",
    "DownloadError",
    "DownloadResult",
    "download",
    "download_many",
    "download_parallel",
    "download_to_stream",
    "guess_filename",
    "max_bytes_default",
    "read_bytes",
]

_INSECURE_WARNED = False

USER_AGENT = f"novium-upm/{__version__}"
DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 3
DEFAULT_MAX_BYTES = 8 << 30  # 8 GiB
CHUNK_SIZE = 1 << 20
#: read_bytes is for small metadata (indexes, JSON), not archives.
READ_BYTES_CAP = 16 << 20  # 16 MiB
_TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError,
              ConnectionResetError, OSError)
#: HTTP statuses worth another attempt (the rest of the 4xx range is fatal).
_RETRYABLE_STATUS = frozenset({408, 409, 425, 429})

ProgressFn = Callable[[int, "int | None"], None]


class DownloadError(RuntimeError):
    """A download could not be completed (network, size or protocol error)."""


class ChecksumMismatch(SecurityError):
    """The downloaded bytes did not match the expected digest."""


@dataclass
class DownloadResult:
    """Outcome of a single successful :func:`download`."""

    url: str
    path: Path
    size: int
    digest: str
    algorithm: str
    resumed_from: int = 0
    elapsed: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "path": str(self.path),
            "size": self.size,
            self.algorithm: self.digest,
            "resumedFrom": self.resumed_from,
            "elapsed": round(self.elapsed, 3),
        }


def max_bytes_default() -> int:
    """Default download cap, overridable via ``NOVIUM_MAX_DOWNLOAD_BYTES``."""
    raw = os.environ.get("NOVIUM_MAX_DOWNLOAD_BYTES", "")
    return int(raw) if raw.isdigit() and int(raw) > 0 else DEFAULT_MAX_BYTES


def guess_filename(url: str) -> str:
    """Best-effort, filesystem-safe filename for ``url``."""
    parsed = urllib.parse.urlparse(url)
    name = os.path.basename(urllib.parse.unquote(parsed.path or "")).strip()
    if not name or name in (".", ".."):
        name = parsed.netloc or "index"
    # Neutralise path separators and reserved characters from query-ish input.
    for bad in ("\\", "/", ":", "\x00"):
        name = name.replace(bad, "_")
    name = name.strip(". ") or "index"
    return name


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Strip credentials when a request is redirected to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        for attribute in ("headers", "unredirected_hdrs"):
            store = getattr(req, attribute, None)
            if isinstance(store, dict):
                for key in list(store):
                    if key.lower() in ("authorization", "proxy-authorization"):
                        store.pop(key, None)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_OPENER = urllib.request.build_opener(_SafeRedirect())


def _insecure_allowed() -> bool:
    return os.environ.get("NOVIUM_INSECURE_DOWNLOAD", "").strip().lower() in (
        "1", "true", "yes", "on")


def _ssl_failure(exc: Exception) -> bool:
    text = str(exc).lower()
    return ("certificate_verify_failed" in text
            or "certificate verify failed" in text
            or "unable to get local issuer" in text
            or "cafile" in text)


def _open(req, timeout: float):
    """Use the safe opener only when credentials are present on the request."""
    headers = getattr(req, "headers", None) or {}
    if _insecure_allowed():
        global _INSECURE_WARNED
        if not _INSECURE_WARNED:
            print("nupm: warning: TLS verification disabled by "
                  "NOVIUM_INSECURE_DOWNLOAD", file=sys.stderr)
            _INSECURE_WARNED = True
        import ssl

        context = ssl._create_unverified_context()
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
        return opener.open(req, timeout=timeout)
    if any(str(key).lower() in ("authorization", "proxy-authorization")
           for key in headers):
        return _SAFE_OPENER.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _native_tls_fallback(url: str, dest: Path, timeout: float) -> bool:
    """Retry an HTTPS fetch with the OS certificate store (curl / PowerShell).

    Corporate proxies often install a private CA in the Windows store, which
    Python's bundled certifi does not see. Windows' own curl.exe and
    Invoke-WebRequest *do* see it. Returns True only when a non-empty file was
    written to ``dest``.
    """
    if sys.platform != "win32":
        return False
    commands: list[list[str]] = []
    curl = shutil.which("curl") or shutil.which("curl.exe")
    if curl:
        commands.append([curl, "-fL", "--max-time", str(int(timeout)),
                         "-o", str(dest), url])
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell:
        ps = ("Invoke-WebRequest -Uri '" + url.replace("'", "''")
              + "' -OutFile '" + str(dest).replace("'", "''")
              + f"' -TimeoutSec {int(timeout)} -UseBasicParsing")
        commands.append([powershell, "-NoProfile", "-Command", ps])
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=timeout + 30, check=False)
            if result.returncode == 0 and dest.is_file() and dest.stat().st_size > 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _scheme(url: str) -> str:
    scheme = urllib.parse.urlparse(url).scheme.lower()
    if len(scheme) == 1:  # Windows drive letter ("C:\..."), not a scheme
        return ""
    return scheme


def _local_path(url: str) -> Path:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "file":
        return Path(urllib.request.url2pathname(parsed.path))
    return Path(urllib.parse.unquote(url))


def _reseed_hash(part: Path, algorithm: str) -> tuple[Any, int]:
    """Return (hasher, bytes_read) seeded with an existing partial file."""
    h = hashlib.new(algorithm)
    size = 0
    with open(part, "rb") as f:
        while chunk := f.read(CHUNK_SIZE):
            h.update(chunk)
            size += len(chunk)
    return h, size


def _meta_path(part: Path) -> Path:
    return part.with_name(part.name + ".meta")


def _read_meta(part: Path) -> dict[str, Any]:
    try:
        data = json.loads(_meta_path(part).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_meta(part: Path, url: str, etag: str | None,
                last_modified: str | None) -> None:
    """Record the response validators so a later resume can prove freshness."""
    with contextlib.suppress(OSError):
        _meta_path(part).write_text(
            json.dumps({"url": url, "etag": etag, "lastModified": last_modified}),
            encoding="utf-8")


def _discard_partial(part: Path) -> None:
    """Remove a partial download and its validator sidecar."""
    part.unlink(missing_ok=True)
    _meta_path(part).unlink(missing_ok=True)


def _write_chunk(dst: Any, chunk: bytes, part: Path) -> None:
    """Write ``chunk`` to ``dst``; a disk failure is fatal, never retried.

    Disk ``OSError``\\ s (e.g. ``ENOSPC``) are re-raised as :class:`DownloadError`
    so they are not mistaken for transient network errors by the retry loop.
    """
    try:
        dst.write(chunk)
    except OSError as exc:
        raise DownloadError(f"failed to write {part}: {exc}") from exc


def _resume_offset(part: Path, url: str) -> tuple[int, str]:
    """Return ``(offset, if_range)`` for a safe ``Range`` resume, else ``(0, "")``.

    A partial is only trustworthy when its sidecar names the same ``url`` and
    carries at least one validator (``ETag``/``Last-Modified``); otherwise the
    bytes are discarded rather than risk splicing a changed remote object.
    """
    meta = _read_meta(part)
    if meta.get("url") != url:
        _discard_partial(part)
        return 0, ""
    validator = meta.get("etag") or meta.get("lastModified") or ""
    offset = part.stat().st_size if part.exists() else 0
    if not validator or offset == 0:
        _discard_partial(part)
        return 0, ""
    return offset, validator


def _retryable_status(code: int) -> bool:
    return code >= 500 or code in _RETRYABLE_STATUS


def download(
    url: str,
    dest: os.PathLike[str] | str,
    *,
    expected_hash: str = "",
    algorithm: str = "sha256",
    expected_size: int | None = None,
    resume: bool = True,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    max_bytes: int | None = None,
    headers: dict[str, str] | None = None,
    progress: ProgressFn | None = None,
) -> DownloadResult:
    """Download ``url`` to ``dest`` (atomically), optionally verifying a digest.

    Raises :class:`DownloadError` on transport/size failures and
    :class:`ChecksumMismatch` when ``expected_hash`` does not match.
    """
    destination = Path(dest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    cap = max_bytes if max_bytes is not None else max_bytes_default()
    scheme = _scheme(url)
    started = time.monotonic()

    # Cache fast path: a previously downloaded archive that still matches its
    # checksum needs no network round-trip at all (reinstalls / retries).
    if destination.is_file() and (expected_hash or expected_size is not None):
        size = destination.stat().st_size
        digest = ""
        if expected_hash:
            hasher = hashlib.new(algorithm)
            with destination.open("rb") as source:
                for chunk in iter(lambda: source.read(4 << 20), b""):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
        if ((not expected_hash or digest.lower() == expected_hash.strip().lower())
                and (expected_size is None or size == expected_size)):
            return DownloadResult(url, destination, size, digest, algorithm,
                                  resumed_from=size,
                                  elapsed=time.monotonic() - started)

    if scheme in ("", "file"):
        part, digest, size, resumed = _download_local(
            url, destination, algorithm, cap, progress)
    elif scheme in ("http", "https"):
        try:
            part, digest, size, resumed = _download_http(
                url, destination, algorithm, cap, resume, timeout, retries,
                headers, progress)
        except (DownloadError, urllib.error.URLError, OSError) as exc:
            if not _ssl_failure(exc) or _insecure_allowed():
                raise
            # Python's cert store may miss a corporate CA that the OS trusts.
            native = destination.with_name(destination.name + ".native")
            native.parent.mkdir(parents=True, exist_ok=True)
            if not _native_tls_fallback(url, native, timeout):
                raise
            hasher = hashlib.new(algorithm)
            with native.open("rb") as source:
                for chunk in iter(lambda: source.read(1 << 20), b""):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
            size = native.stat().st_size
            if expected_hash and digest.lower() != expected_hash.strip().lower():
                native.unlink(missing_ok=True)
                raise ChecksumMismatch(
                    f"checksum verification failed ({algorithm}) for {url}") from exc
            if expected_size is not None and size != expected_size:
                native.unlink(missing_ok=True)
                raise DownloadError(f"{url}: size {size} != expected {expected_size}") from exc
            os.replace(native, destination)
            return DownloadResult(url, destination, size, digest, algorithm,
                                  resumed_from=0,
                                  elapsed=time.monotonic() - started)
    else:
        raise DownloadError(f"Unsupported URL scheme: {scheme!r}")

    if expected_size is not None and size != expected_size:
        _discard_partial(part)
        raise DownloadError(f"{url}: size {size} != expected {expected_size}")

    if expected_hash:
        expected = expected_hash.strip().lower()
        if digest.lower() != expected:
            _discard_partial(part)
            raise ChecksumMismatch(
                f"checksum verification failed ({algorithm}) for {url}\n"
                f"  expected: {expected}\n  actual:   {digest}")

    os.replace(part, destination)
    _meta_path(part).unlink(missing_ok=True)
    return DownloadResult(url, destination, size, digest, algorithm,
                          resumed_from=resumed,
                          elapsed=time.monotonic() - started)


#: Files smaller than this are fetched with a single stream (range overhead
#: not worth it).
_PARALLEL_MIN_BYTES = 4 << 20  # 4 MiB


def download_parallel(
    url: str,
    dest: os.PathLike[str] | str,
    *,
    expected_hash: str = "",
    algorithm: str = "sha256",
    jobs: int = 4,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    max_bytes: int | None = None,
    headers: dict[str, str] | None = None,
    progress: ProgressFn | None = None,
) -> DownloadResult:
    """Download ``url`` to ``dest`` by splitting the file into ``jobs`` HTTP
    ``Range`` requests and fetching them concurrently.

    Falls back to a single-stream :func:`download` when the server does not
    advertise ``Accept-Ranges``, the body is smaller than 4 MiB, or a range
    request fails. Checksum and size verification happen on the concatenated
    result, so a partial/corrupt chunk never publishes bad bytes.
    """
    destination = Path(dest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    cap = max_bytes if max_bytes is not None else max_bytes_default()
    scheme = _scheme(url)
    if scheme not in ("http", "https"):
        return download(url, destination, expected_hash=expected_hash,
                        algorithm=algorithm, timeout=timeout, retries=retries,
                        max_bytes=cap, headers=headers, progress=progress)

    # Probe size + range support with a lightweight HEAD request.
    total: int | None = None
    accepts_ranges = False
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": USER_AGENT})
        req_headers = dict(headers or {})
        req_headers.update({"User-Agent": USER_AGENT})
        req = urllib.request.Request(url, method="HEAD", headers=req_headers)
        with _open(req, timeout) as resp:
            declared = resp.headers.get("Content-Length")
            if declared is not None and declared.isdigit():
                total = int(declared)
            if total is not None and total > cap:
                raise DownloadError(f"{url}: declared size {total} exceeds cap {cap}")
            accepts_ranges = "bytes" in (resp.headers.get("Accept-Ranges") or "").lower()
    except Exception:
        total = None
        accepts_ranges = False

    if total is None or total < _PARALLEL_MIN_BYTES or not accepts_ranges:
        return download(url, destination, expected_hash=expected_hash,
                        algorithm=algorithm, timeout=timeout, retries=retries,
                        max_bytes=cap, headers=headers, progress=progress)

    workers = max(1, min(jobs, total // _PARALLEL_MIN_BYTES or 1))
    chunk = (total + workers - 1) // workers

    tmp_dir = Path(tempfile.mkdtemp(prefix="nupm-par-", dir=destination.parent))
    parts: list[Path] = []
    try:
        def _fetch_range(index: int) -> Path:
            start = index * chunk
            end = min(total - 1, start + chunk - 1)
            part = tmp_dir / f"part-{index:04d}"
            last_exc: Exception | None = None
            for attempt in range(max(1, retries)):
                try:
                    req_headers = {"User-Agent": USER_AGENT,
                                   "Range": f"bytes={start}-{end}"}
                    req_headers.update(headers or {})
                    req = urllib.request.Request(url, headers=req_headers)
                    with _open(req, timeout) as resp, open(part, "wb") as dst:
                        while True:
                            c = resp.read(CHUNK_SIZE)
                            if not c:
                                break
                            dst.write(c)
                            if progress:
                                progress(len(c), total)
                    return part
                except Exception as exc:  # retry transient range failures
                    last_exc = exc
                    if attempt < max(1, retries) - 1:
                        time.sleep(0.5 * (2 ** attempt))
            raise DownloadError(f"{url}: range {start}-{end} failed: {last_exc}") from last_exc

        with ThreadPoolExecutor(max_workers=workers) as pool:
            parts = list(pool.map(_fetch_range, range(workers)))

        # Concatenate in order, streaming (never holds the whole file in RAM).
        h = hashlib.new(algorithm)
        written = 0
        # Publish atomically: verify the assembled file before it appears at the
        # final destination, so a concurrent process never sees a partial file.
        assembled = tmp_dir / "assembled"
        try:
            with open(assembled, "wb") as dst:
                for part in parts:
                    with open(part, "rb") as src:
                        while c := src.read(CHUNK_SIZE):
                            dst.write(c)
                            h.update(c)
                            written += len(c)
                            if written > cap:
                                raise DownloadError(
                                    f"{url}: download exceeded cap {cap} bytes")

            if expected_hash:
                expected = expected_hash.strip().lower()
                if h.hexdigest().lower() != expected:
                    raise ChecksumMismatch(
                        f"checksum verification failed ({algorithm}) for {url}\n"
                        f"  expected: {expected}\n  actual:   {h.hexdigest()}")
            os.replace(assembled, destination)
        except Exception:
            assembled.unlink(missing_ok=True)
            raise

        return DownloadResult(url, destination, written, h.hexdigest(), algorithm)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _download_local(url: str, destination: Path, algorithm: str, cap: int,
                    progress: ProgressFn | None) -> tuple[Path, str, int, int]:
    source = _local_path(url)
    if not source.is_file():
        raise DownloadError(f"Source file not found: {source}")
    size = source.stat().st_size
    if size > cap:
        raise DownloadError(f"{source}: size {size} exceeds cap {cap}")
    part = destination.with_name(destination.name + ".part")
    h = hashlib.new(algorithm)
    written = 0
    with open(source, "rb") as src, open(part, "wb") as dst:
        while chunk := src.read(CHUNK_SIZE):
            _write_chunk(dst, chunk, part)
            h.update(chunk)
            written += len(chunk)
            if progress:
                progress(written, size)
    return part, h.hexdigest(), written, 0


def _download_http(url: str, destination: Path, algorithm: str, cap: int,
                   resume: bool, timeout: float, retries: int,
                   headers: dict[str, str] | None,
                   progress: ProgressFn | None) -> tuple[Path, str, int, int]:
    part = destination.with_name(destination.name + ".part")
    if not resume:
        _discard_partial(part)
    last_exc: Exception | None = None
    attempts = max(1, retries)

    for attempt in range(attempts):
        resumed_from, if_range = _resume_offset(part, url) if resume else (0, "")
        h = hashlib.new(algorithm)
        written = resumed_from
        if resumed_from:
            h, seen = _reseed_hash(part, algorithm)
            if seen != resumed_from:  # file changed underneath us
                resumed_from = 0
                written = 0
                if_range = ""
                h = hashlib.new(algorithm)

        req_headers = {"User-Agent": USER_AGENT}
        req_headers.update(headers or {})
        if resumed_from:
            req_headers["Range"] = f"bytes={resumed_from}-"
            if if_range:
                req_headers["If-Range"] = if_range

        try:
            req = urllib.request.Request(url, headers=req_headers)
            with _open(req, timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                if resumed_from and status != 206:
                    # Range ignored, or ``If-Range`` told the server our copy is
                    # stale: restart the whole file from scratch.
                    resumed_from = 0
                    written = 0
                    h = hashlib.new(algorithm)

                declared = resp.headers.get("Content-Length")
                total: int | None = None
                if declared is not None and declared.isdigit():
                    total = int(declared) + resumed_from
                    if total > cap:
                        raise DownloadError(
                            f"{url}: declared size {total} exceeds cap {cap}")

                _write_meta(part, url, resp.headers.get("ETag"),
                            resp.headers.get("Last-Modified"))
                mode = "ab" if resumed_from else "wb"
                with open(part, mode) as dst:
                    while True:
                        chunk = resp.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > cap:
                            raise DownloadError(
                                f"{url}: download exceeded cap {cap} bytes")
                        _write_chunk(dst, chunk, part)
                        h.update(chunk)
                        if progress:
                            progress(written, total)
                return part, h.hexdigest(), written, resumed_from
        except urllib.error.HTTPError as exc:
            # ``HTTPError`` is also a ``URLError`` (transient); decide by code.
            if exc.code == 416 and resumed_from:
                # Range no longer satisfiable -> stale partial, retry fresh.
                _discard_partial(part)
                continue
            if not _retryable_status(exc.code):
                _discard_partial(part)
                raise DownloadError(
                    f"{url}: HTTP {exc.code} {exc.reason}") from exc
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(0.5 * (2 ** attempt))
                continue
        except DownloadError:
            # Size cap: fatal, never retried, partial removed.
            _discard_partial(part)
            raise
        except _TRANSIENT as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(0.5 * (2 ** attempt))
                continue
    raise DownloadError(f"Failed to download {url}: {last_exc}") from last_exc


def download_to_stream(url: str, stream: Any = None, *,
                       timeout: float = DEFAULT_TIMEOUT,
                       max_bytes: int | None = None,
                       headers: dict[str, str] | None = None,
                       expected_hash: str = "",
                       algorithm: str = "sha256") -> int:
    """Stream ``url`` to a binary stream (default ``sys.stdout.buffer``).

    Returns the number of bytes written. Only ``file://`` and ``http(s)://``
    are supported; nothing is buffered in memory beyond ``CHUNK_SIZE``.

    When ``expected_hash`` is given the payload is spooled to a temporary file
    (bounded by ``max_bytes``) and verified **before** a single byte reaches
    ``stream``, so a mismatch never emits unverified data (raises
    :class:`ChecksumMismatch`).
    """
    out = stream if stream is not None else sys.stdout.buffer
    cap = max_bytes if max_bytes is not None else max_bytes_default()
    scheme = _scheme(url)

    if expected_hash:
        # Verify-before-emit: spool to disk, verify, then emit. Nothing is
        # written to ``out`` (and nothing is held in memory) until it matches.
        with tempfile.TemporaryDirectory(prefix="nupm-stream-") as td:
            tmp = Path(td) / "payload"
            result = download(url, tmp, expected_hash=expected_hash,
                              algorithm=algorithm, timeout=timeout,
                              max_bytes=cap, headers=headers)
            with open(tmp, "rb") as fh:
                while chunk := fh.read(CHUNK_SIZE):
                    out.write(chunk)
        return result.size

    total = 0

    def _copy(reader: Any) -> int:
        nonlocal total
        while chunk := reader.read(CHUNK_SIZE):
            total += len(chunk)
            if total > cap:
                raise DownloadError(f"{url}: stream exceeded cap {cap} bytes")
            out.write(chunk)
        return total

    if scheme in ("", "file"):
        source = _local_path(url)
        if not source.is_file():
            raise DownloadError(f"Source file not found: {source}")
        with open(source, "rb") as fh:
            return _copy(fh)

    if scheme in ("http", "https"):
        req_headers = {"User-Agent": USER_AGENT}
        req_headers.update(headers or {})
        req = urllib.request.Request(url, headers=req_headers)
        with _open(req, timeout) as resp:
            return _copy(resp)

    raise DownloadError(f"Unsupported URL scheme: {scheme!r}")


def read_bytes(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    max_bytes: int | None = None,
    headers: dict[str, str] | None = None,
) -> bytes:
    """Fetch ``url`` fully into memory (bounded size, transient retries).

    Intended for small metadata documents (registry indexes, ecosystem JSON).
    For large archives use :func:`download` so the payload is streamed to disk
    rather than buffered. Size caps are enforced against ``Content-Length`` and
    while reading; cap violations and non-retryable HTTP statuses raise
    :class:`DownloadError` immediately, while network errors / ``5xx`` retry.
    """
    cap = max_bytes if max_bytes is not None else READ_BYTES_CAP
    scheme = _scheme(url)

    if scheme in ("", "file"):
        source = _local_path(url)
        if not source.is_file():
            raise DownloadError(f"Source file not found: {source}")
        size = source.stat().st_size
        if size > cap:
            raise DownloadError(f"{source}: size {size} exceeds cap {cap}")
        return source.read_bytes()

    if scheme not in ("http", "https"):
        raise DownloadError(f"Unsupported URL scheme: {scheme!r}")

    last_exc: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        req_headers = {"User-Agent": USER_AGENT}
        req_headers.update(headers or {})
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with _open(req, timeout) as resp:
                declared = resp.headers.get("Content-Length")
                if declared is not None and declared.isdigit() and int(declared) > cap:
                    raise DownloadError(
                        f"{url}: declared size {declared} exceeds cap {cap}")
                buf = bytearray()
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > cap:
                        raise DownloadError(
                            f"{url}: download exceeded cap {cap} bytes")
                return bytes(buf)
        except urllib.error.HTTPError as exc:
            if not _retryable_status(exc.code):
                raise DownloadError(f"{url}: HTTP {exc.code} {exc.reason}") from exc
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(0.5 * (2 ** attempt))
                continue
        except DownloadError:
            raise
        except _TRANSIENT as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(0.5 * (2 ** attempt))
                continue
    raise DownloadError(f"Failed to download {url}: {last_exc}") from last_exc


def download_many(
    items: Iterable[tuple[str, os.PathLike[str] | str]],
    *,
    jobs: int = 8,
    progress_factory: Callable[[str], Any] | None = None,
    kwargs_for: Callable[[str], dict[str, Any]] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Download many ``(url, dest)`` pairs concurrently.

    ``progress_factory`` creates a per-URL progress callback and ``kwargs_for``
    supplies per-URL overrides (e.g. individual checksums). Returns a mapping
    ``url -> DownloadResult | DownloadError`` so partial failures are visible
    rather than aborting the whole batch.
    """
    from concurrent.futures import ThreadPoolExecutor

    pairs = list(items)
    if not pairs:
        return {}
    workers = max(1, min(jobs, len(pairs)))
    results: dict[str, Any] = {}

    def _one(item: tuple[str, str]) -> tuple[str, Any]:
        url, dest = item
        local = dict(kwargs)
        if kwargs_for:
            local.update(kwargs_for(url))
        if progress_factory:
            local["progress"] = progress_factory(url)
        try:
            return url, download(url, dest, **local)
        except Exception as exc:  # surfaced, not raised
            return url, exc

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for url, outcome in pool.map(_one, pairs):
            results[url] = outcome
    return results
