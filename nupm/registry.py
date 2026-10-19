"""Registry client, publisher, packager, and local registry server for NUPM."""

from __future__ import annotations

import contextlib
import http.server
import json
import os
import socketserver
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .locking import FileLock
from .manifest import NoviumManifest
from .security import hash_file, verify_checksum
from .signing import TrustStore, verify_index_signature, verify_package_signature


class RegistryError(RuntimeError):
    pass


class RegistrySignatureError(RegistryError):
    """A signature/trust failure — always fatal, never silently degraded."""


_USER_AGENT = f"novium-upm/{__version__}"
#: Default HTTP timeout (seconds) for index/metadata and archive reads.
HTTP_TIMEOUT = 30.0
#: Transient-failure retry policy for HTTP GETs.
HTTP_RETRIES = 3
#: Hard caps (bytes) so a hostile/broken registry cannot exhaust memory.
INDEX_MAX_BYTES = 64 << 20          # 64 MiB index
DEFAULT_MAX_DOWNLOAD_BYTES = 8 << 30  # 8 GiB archive (override: NOVIUM_MAX_DOWNLOAD_BYTES)


def _max_download_bytes() -> int:
    raw = os.environ.get("NOVIUM_MAX_DOWNLOAD_BYTES", "")
    if raw.isdigit():
        return int(raw)
    return DEFAULT_MAX_DOWNLOAD_BYTES


def _http_get_bytes(url: str, timeout: float, max_bytes: int,
                    retries: int = HTTP_RETRIES) -> bytes:
    """GET ``url`` with bounded size, retries and exponential backoff.

    Size is enforced against ``Content-Length`` (when advertised) and while
    streaming. Size violations raise :class:`RegistryError` immediately and are
    **not** retried; transient network errors are retried with backoff.
    """
    last_exc: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                declared = resp.headers.get("Content-Length")
                if declared is not None:
                    try:
                        if int(declared) > max_bytes:
                            raise RegistryError(
                                f"{url}: declared size {declared} exceeds cap {max_bytes}")
                    except ValueError:
                        pass
                buf = bytearray()
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise RegistryError(
                            f"{url}: download exceeded cap {max_bytes} bytes")
                return bytes(buf)
        except RegistryError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(0.5 * (2 ** attempt))
    raise RegistryError(f"Failed to fetch {url}: {last_exc}") from last_exc


class PackageRegistry:
    """Manages connections to local and remote package registries."""

    def __init__(self, registry_url: str | None = None,
                 trust_store: TrustStore | None = None,
                 require_signature: bool = False):
        self.url = registry_url or os.environ.get("NOVIUM_REGISTRY", "")
        self.trust_store = trust_store
        self.require_signature = require_signature
        self._cached_index: dict[str, Any] | None = None

    def load_index(self) -> dict[str, Any]:
        """Fetch and parse registry JSON index (bounded size, retried)."""
        if self._cached_index:
            return self._cached_index

        if not self.url:
            return {"packages": {}}

        parsed = urllib.parse.urlparse(self.url)
        content_bytes: bytes

        if parsed.scheme in ("", "file"):
            file_path = Path(urllib.request.url2pathname(parsed.path if parsed.scheme else self.url))
            if not file_path.exists():
                raise RegistryError(f"Registry index file not found: {file_path}")
            if file_path.stat().st_size > INDEX_MAX_BYTES:
                raise RegistryError(f"Registry index {file_path} exceeds {INDEX_MAX_BYTES} bytes")
            content_bytes = file_path.read_bytes()
        elif parsed.scheme in ("http", "https"):
            content_bytes = _http_get_bytes(self.url, HTTP_TIMEOUT, INDEX_MAX_BYTES)
        else:
            raise RegistryError(f"Unsupported registry protocol: {parsed.scheme}")

        try:
            data = json.loads(content_bytes.decode("utf-8"))
        except Exception as e:
            raise RegistryError(f"Invalid JSON in registry index: {e}") from e

        if not isinstance(data.get("packages"), dict):
            raise RegistryError("Registry index must contain a 'packages' dictionary.")

        # Supply-chain gate: fail closed when a signature is required.
        signature = data.get("signature")
        if signature is None:
            if self.require_signature:
                raise RegistrySignatureError(
                    f"registry {self.url!r} index is unsigned but --require-signature is set")
        else:
            ok, reason = verify_index_signature(data, self.trust_store)
            if not ok:
                raise RegistrySignatureError(f"registry {self.url!r} index signature rejected: {reason}")

        self._cached_index = data
        return data

    def get_package_versions(self, name: str) -> dict[str, Any]:
        """Return dict of available versions for a package name."""
        index = self.load_index()
        return index.get("packages", {}).get(name, {})

    def download_package(self, url: str, expected_sha256: str = "",
                         signature: Any = None) -> bytes:
        """Download/read a package archive (bounded), verify checksum and, if
        provided, its Ed25519 signature (fail-closed under ``require_signature``).
        """
        parsed = urllib.parse.urlparse(url)
        payload: bytes

        if parsed.scheme in ("", "file"):
            p = Path(urllib.request.url2pathname(parsed.path if parsed.scheme else url))
            if not p.is_file():
                raise RegistryError(f"Package file not found: {p}")
            cap = _max_download_bytes()
            if p.stat().st_size > cap:
                raise RegistryError(f"Package file {p} exceeds cap {cap} bytes")
            payload = p.read_bytes()
        elif parsed.scheme in ("http", "https"):
            payload = _http_get_bytes(url, HTTP_TIMEOUT, _max_download_bytes())
        else:
            raise RegistryError(f"Unsupported download scheme: {parsed.scheme}")

        if expected_sha256:
            verify_checksum(payload, expected_sha256)

        # A per-package signature is defense-in-depth on top of the (signed)
        # index, which already authenticates this package's sha256. Verify it
        # when present; the index signature is what `require_signature` gates.
        if signature is not None:
            ok, reason = verify_package_signature(payload, signature, self.trust_store)
            if not ok:
                raise RegistrySignatureError(f"package {url!r} signature rejected: {reason}")

        return payload

    @staticmethod
    def pack(project_dir: Path, out_dir: Path | None = None, version_override: str | None = None) -> tuple[Path, dict[str, Any]]:
        """Package a directory with novium.json into a .nupkg zip archive."""
        manifest = NoviumManifest.load(project_dir)
        version_str = str(version_override) if version_override else str(manifest.version)
        output_folder = (out_dir or project_dir / "dist").resolve()
        output_folder.mkdir(parents=True, exist_ok=True)

        package_filename = f"{manifest.name}-{version_str}.nupkg"
        archive_path = output_folder / package_filename

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(project_dir):
                # Filter out build dirs, venvs, and git
                dirs[:] = [d for d in dirs if d not in {".git", ".novium", "dist", "build", "target", "__pycache__", "node_modules", ".venv"}]
                for f in files:
                    full_path = Path(root) / f
                    arcname = full_path.relative_to(project_dir)
                    zf.write(full_path, arcname)

        sha = hash_file(archive_path)
        meta_entry = {
            "name": manifest.name,
            "version": version_str,
            "kind": manifest.kind,
            "url": archive_path.as_uri(),
            "sha256": sha,
            "dependencies": manifest.dependencies,
            "c_dependencies": manifest.c_dependencies,
            "model_dependencies": manifest.model_dependencies,
            "dataset_dependencies": manifest.dataset_dependencies,
            "python_dependencies": manifest.python_dependencies,
            "crate_dependencies": manifest.crate_dependencies,
            "skill_dependencies": manifest.skill_dependencies,
            "hardware_profiles": manifest.hardware_profiles,
            "options": {"description": manifest.description, "license": manifest.license},
        }
        return archive_path, meta_entry

    @staticmethod
    def publish_local(project_dir: Path, registry_dir: Path, version_override: str | None = None,
                      sign_key: str = "", publisher: str = "") -> dict[str, Any]:
        """Pack and publish to a local directory-based registry.

        The index is updated under an exclusive file lock and written
        atomically (temp file + replace), so concurrent publishers cannot
        corrupt ``registry.json``. With ``sign_key`` each archive is
        additionally signed (defense-in-depth on top of the signed index).
        """
        registry_dir = registry_dir.resolve()
        registry_dir.mkdir(parents=True, exist_ok=True)
        index_file = registry_dir / "registry.json"
        lock_file = registry_dir / ".registry.lock"

        archive, meta = PackageRegistry.pack(project_dir, registry_dir / "pkgs", version_override=version_override)
        meta["url"] = archive.as_uri()
        if sign_key:
            from .signing import key_id as _key_id
            from .signing import public_from_private, sign_bytes
            pub = public_from_private(sign_key)
            meta["signature"] = {
                "algo": "ed25519",
                "key_id": _key_id(pub),
                "publisher": publisher,
                "public_key": pub,
                "value": sign_bytes(archive.read_bytes(), sign_key),
            }

        with FileLock(lock_file):
            index: dict[str, Any] = {"registry_version": "1.0", "packages": {}}
            if index_file.is_file():
                with contextlib.suppress(Exception):
                    index = json.loads(index_file.read_text(encoding="utf-8"))

            index.setdefault("packages", {}).setdefault(meta["name"], {})[meta["version"]] = meta

            with tempfile.NamedTemporaryFile(
                    "w", encoding="utf-8", dir=registry_dir, delete=False) as tf:
                tf.write(json.dumps(index, indent=2, sort_keys=True) + "\n")
                temp_path = Path(tf.name)
            temp_path.replace(index_file)
        return meta

    @staticmethod
    def serve(registry_dir: Path, host: str = "127.0.0.1", port: int = 8900) -> None:
        """Run a threaded HTTP registry server (directory listing disabled)."""
        print(f"Novium Universal Package Registry running at http://{host}:{port}/")
        print(f"Serving packages from {registry_dir}")
        print("Press Ctrl+C to stop.")

        with (
            RegistryHTTPServer((host, port), _make_registry_handler(registry_dir)) as httpd,
            contextlib.suppress(KeyboardInterrupt),
        ):
            httpd.serve_forever()


class RegistryHTTPServer(socketserver.ThreadingTCPServer):
    """Threaded so one slow client cannot block the whole registry."""
    allow_reuse_address = True
    daemon_threads = True


def _make_registry_handler(registry_dir: Path) -> type[http.server.SimpleHTTPRequestHandler]:
    """HTTP handler that serves files but refuses directory listings."""

    class _RegistryHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any):
            super().__init__(*args, directory=str(registry_dir), **kwargs)

        def list_directory(self, path: str | os.PathLike[str]) -> None:
            self.send_error(403, "Directory listing disabled")
            return None

    return _RegistryHandler

