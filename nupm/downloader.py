"""Cross-platform file downloader for NUPM.

A first-class, dependency-free (stdlib ``urllib``) downloader used both by the
package manager (registry archives) and by the standalone ``nupm fetch``
command. Features:

* ``file://`` (and bare paths), ``http://`` and ``https://`` sources;
* streaming to disk (never buffers the whole payload in memory);
* incremental checksum (``sha256`` by default, any ``hashlib`` algorithm);
* hard size caps (defence against hostile/oversized responses);
* automatic retries with exponential backoff for transient network errors;
* **resumable** HTTP downloads via ``Range`` (writes a ``<dest>.part`` file);
* **atomic** publish: the destination only appears once fully written and
  verified (``os.replace`` — atomic on Windows and POSIX);
* optional progress callback and ``--stdout`` streaming.

This module is intentionally free of any Novium-specific imports beyond
``nupm.security`` so it can be reused/tested in isolation.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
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
    "download_to_stream",
    "guess_filename",
    "max_bytes_default",
]

USER_AGENT = f"novium-upm/{__version__}"
DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 3
DEFAULT_MAX_BYTES = 8 << 30  # 8 GiB
CHUNK_SIZE = 1 << 16
_TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError,
              ConnectionResetError, OSError)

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

    if scheme in ("", "file"):
        part, digest, size, resumed = _download_local(
            url, destination, algorithm, cap, progress)
    elif scheme in ("http", "https"):
        part, digest, size, resumed = _download_http(
            url, destination, algorithm, cap, resume, timeout, retries,
            headers, progress)
    else:
        raise DownloadError(f"Unsupported URL scheme: {scheme!r}")

    if expected_size is not None and size != expected_size:
        part.unlink(missing_ok=True)
        raise DownloadError(f"{url}: size {size} != expected {expected_size}")

    if expected_hash:
        expected = expected_hash.strip().lower()
        if digest.lower() != expected:
            part.unlink(missing_ok=True)
            raise ChecksumMismatch(
                f"checksum verification failed ({algorithm}) for {url}\n"
                f"  expected: {expected}\n  actual:   {digest}")

    os.replace(part, destination)
    return DownloadResult(url, destination, size, digest, algorithm,
                          resumed_from=resumed,
                          elapsed=time.monotonic() - started)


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
            dst.write(chunk)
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
    last_exc: Exception | None = None
    attempts = max(1, retries)

    for attempt in range(attempts):
        resumed_from = part.stat().st_size if (resume and part.exists()) else 0
        h = hashlib.new(algorithm)
        written = resumed_from
        if resumed_from:
            h, seen = _reseed_hash(part, algorithm)
            if seen != resumed_from:  # file changed underneath us
                resumed_from = 0
                written = 0
                h = hashlib.new(algorithm)
            else:
                written = seen

        req_headers = {"User-Agent": USER_AGENT}
        req_headers.update(headers or {})
        if resumed_from:
            req_headers["Range"] = f"bytes={resumed_from}-"

        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                if resumed_from and status != 206:
                    # Server ignored Range: restart from scratch.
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
                        dst.write(chunk)
                        h.update(chunk)
                        if progress:
                            progress(written, total)
                return part, h.hexdigest(), written, resumed_from
        except DownloadError:
            # Size cap: fatal, never retried, partial removed.
            part.unlink(missing_ok=True)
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
                       headers: dict[str, str] | None = None) -> int:
    """Stream ``url`` to a binary stream (default ``sys.stdout.buffer``).

    Returns the number of bytes written. Only ``file://`` and ``http(s)://``
    are supported; nothing is buffered beyond ``CHUNK_SIZE``.
    """
    out = stream if stream is not None else sys.stdout.buffer
    cap = max_bytes if max_bytes is not None else max_bytes_default()
    scheme = _scheme(url)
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _copy(resp)

    raise DownloadError(f"Unsupported URL scheme: {scheme!r}")


def download_many(
    items: Iterable[tuple[str, os.PathLike[str] | str]],
    *,
    jobs: int = 8,
    **kwargs: Any,
) -> dict[str, Any]:
    """Download many ``(url, dest)`` pairs concurrently.

    Returns a mapping ``url -> DownloadResult | DownloadError`` so partial
    failures are visible rather than aborting the whole batch.
    """
    from concurrent.futures import ThreadPoolExecutor

    pairs = list(items)
    if not pairs:
        return {}
    workers = max(1, min(jobs, len(pairs)))
    results: dict[str, Any] = {}

    def _one(item: tuple[str, str]) -> tuple[str, Any]:
        url, dest = item
        try:
            return url, download(url, dest, **kwargs)
        except Exception as exc:  # surfaced, not raised
            return url, exc

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for url, outcome in pool.map(_one, pairs):
            results[url] = outcome
    return results
