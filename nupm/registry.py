"""Registry client, publisher, packager, and local registry server for NUPM."""

from __future__ import annotations

import contextlib
import http.server
import json
import os
import socketserver
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from .downloader import DownloadError as _DownloadError
from .downloader import download_parallel as _download_parallel
from .downloader import read_bytes as _read_bytes
from .locking import FileLock
from .manifest import NoviumManifest
from .security import hash_file, verify_checksum, verify_signature_file
from .signing import TrustStore, verify_index_signature, verify_package_signature


def _is_relative_ref(value: str) -> bool:
    """True for archive refs that should be resolved against the index URL."""
    if not value or value.startswith(("/", "\\")):
        return False
    # A scheme (http:, file:, or a Windows drive letter C:) means absolute.
    return ":" not in value.split("/", 1)[0]


class RegistryError(RuntimeError):
    pass


class RegistrySignatureError(RegistryError):
    """A signature/trust failure — always fatal, never silently degraded."""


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


def _auth_headers() -> dict[str, str]:
    """Build HTTP authorization headers from environment variables.

    Supports:
      - NOVIUM_REGISTRY_TOKEN       -> Bearer token
      - NOVIUM_REGISTRY_USER + NOVIUM_REGISTRY_PASS -> Basic auth
    """
    headers: dict[str, str] = {}
    token = os.environ.get("NOVIUM_REGISTRY_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
        # Share servers (remote publish targets) authenticate via the
        # dedicated token header instead of Authorization.
        headers["X-Nupm-Token"] = token
    user = os.environ.get("NOVIUM_REGISTRY_USER", "").strip()
    password = os.environ.get("NOVIUM_REGISTRY_PASS", "").strip()
    if user:
        import base64
        credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {credentials}"
    return headers


def _http_get_bytes(url: str, timeout: float, max_bytes: int,
                    retries: int = HTTP_RETRIES,
                    headers: dict[str, str] | None = None) -> bytes:
    """GET ``url`` with bounded size and transient retries (see downloader).

    Delegates to :func:`nupm.downloader.read_bytes` so the registry shares one
    hardened fetch implementation; failures surface as :class:`RegistryError`.
    """
    try:
        return _read_bytes(url, timeout=timeout, retries=retries,
                           max_bytes=max_bytes, headers=headers)
    except _DownloadError as exc:
        raise RegistryError(str(exc)) from exc


#: Hosted static registry used when the caller does not configure one.
#: Published via GitHub Pages; `nupm search` / `nupm install` consult it by
#: default so a fresh install finds real packages with zero configuration.
DEFAULT_REGISTRY_URL = (
    "https://invarisum.github.io/Novium-Universal-Package-Manager/"
    "registry.json"
)


class PackageRegistry:
    """Manages connections to local and remote package registries."""

    def __init__(self, registry_url: str | None = None,
                 trust_store: TrustStore | None = None,
                 require_signature: bool = False,
                 headers: dict[str, str] | None = None):
        # Resolution order: explicit URL/path -> $NOVIUM_REGISTRY -> the
        # hosted default. (An empty string counts as "not configured"; pass a
        # local directory explicitly to hit a local registry.)
        self.url = (registry_url
                    or os.environ.get("NOVIUM_REGISTRY", "")
                    or DEFAULT_REGISTRY_URL)
        self.trust_store = trust_store
        self.require_signature = require_signature
        self._cached_index: dict[str, Any] | None = None
        self.headers = dict(headers or {})
        self.headers.update(_auth_headers())

    def _headers_for(self, url: str) -> dict[str, str]:
        """Only send registry credentials to the configured registry host."""
        try:
            import urllib.parse

            target = urllib.parse.urlparse(url).netloc.lower()
            origin = urllib.parse.urlparse(self.url).netloc.lower()
        except Exception:
            target = origin = ""
        if not target or not origin or target != origin:
            return {key: value for key, value in self.headers.items()
                    if key.lower() not in ("authorization", "proxy-authorization")}
        return dict(self.headers)

    def load_index(self) -> dict[str, Any]:
        """Fetch and parse registry JSON index (bounded size, retried).

        Accepts a file path, a directory containing ``registry.json``, a
        ``file://`` URL, or an HTTP(S) URL. Relative package URLs in the index
        are resolved against the index location, and nested ``options`` are
        flattened so handlers see layout hints.
        """
        if self._cached_index:
            return self._cached_index

        # (self.url is never empty: __init__ falls back to the hosted
        # default when nothing is configured.)

        # A Windows drive-letter path ("D:\a\...") is not a URL scheme: urlparse
        # would read "D:" as the scheme and strip the drive letter from the path
        # ("D:\a\..." -> "\a\..."). Normalize to an absolute file:// URL so the
        # drive survives urlparse + url2pathname on every drive.
        if (
            len(self.url) >= 3
            and self.url[0].isalpha()
            and self.url[1] == ":"
            and self.url[2] in "\\/"
        ):
            self.url = Path(self.url).as_uri()

        # Persistent cache for unsigned HTTP indexes: repeated commands do not
        # pay for a network round-trip. Signed indexes are always verified
        # fresh (a cache would bypass the trust gate), and local files are
        # already fast enough that a cache would only add staleness.
        from . import fastcache

        parsed = urllib.parse.urlparse(self.url)
        cache_key = f"registry-index:v1:{self.url}"
        cacheable = parsed.scheme in ("http", "https") and not self.require_signature
        if cacheable and fastcache.enabled():
            cached = fastcache.get(cache_key, 60.0, lambda: None)
            if isinstance(cached, dict) and "packages" in cached:
                self._cached_index = cached
                return cached
        # A Windows drive letter is not a URL scheme (urlparse reads "C:" as one).
        is_file_ref = parsed.scheme in ("", "file") or (
            len(parsed.scheme) == 1 and parsed.scheme.isalpha()
        )
        content_bytes: bytes
        base_url = ""

        if is_file_ref:
            raw_path = parsed.path if parsed.scheme in ("file",) or len(parsed.scheme) == 1 else self.url
            file_path = Path(urllib.request.url2pathname(raw_path))
            if file_path.is_dir():
                file_path = file_path / "registry.json"
            if not file_path.exists():
                raise RegistryError(f"Registry index file not found: {file_path}")
            if file_path.stat().st_size > INDEX_MAX_BYTES:
                raise RegistryError(f"Registry index {file_path} exceeds {INDEX_MAX_BYTES} bytes")
            content_bytes = file_path.read_bytes()
            base_url = file_path.parent.resolve().as_uri() + "/"
        elif parsed.scheme in ("http", "https"):
            content_bytes = _http_get_bytes(self.url, HTTP_TIMEOUT, INDEX_MAX_BYTES,
                                            headers=self.headers)
            base_url = self.url.rsplit("/", 1)[0] + "/"
        else:
            raise RegistryError(f"Unsupported registry protocol: {parsed.scheme}")

        try:
            data = json.loads(content_bytes.decode("utf-8"))
        except Exception as e:
            raise RegistryError(f"Invalid JSON in registry index: {e}") from e

        if not isinstance(data.get("packages"), dict):
            raise RegistryError("Registry index must contain a 'packages' dictionary.")

        # Supply-chain gate: fail closed when a signature is required. This
        # must run BEFORE normalization: the signature covers the original
        # bytes, so mutating entries first would invalidate it.
        signature = data.get("signature")
        if signature is None:
            if self.require_signature:
                raise RegistrySignatureError(
                    f"registry {self.url!r} index is unsigned but --require-signature is set")
        else:
            if self.require_signature and self.trust_store is None:
                raise RegistrySignatureError(
                    f"registry {self.url!r} requires a trust store for signature verification")
            ok, reason = verify_index_signature(data, self.trust_store)
            if not ok:
                raise RegistrySignatureError(f"registry {self.url!r} index signature rejected: {reason}")

        # Normalize entries after signature verification: relative archive
        # URLs become absolute against the index location, and nested options
        # are flattened so handlers see layout hints.
        for versions in data["packages"].values():
            if not isinstance(versions, dict):
                continue
            for entry in versions.values():
                if not isinstance(entry, dict):
                    continue
                options = entry.get("options")
                if isinstance(options, dict):
                    for key, value in options.items():
                        # An entry's real artifact location is ``url``. Do not
                        # let a flattened option (e.g. winget's source *label*
                        # ``"winget-pkgs"``) shadow it as ``source``: the
                        # solver prefers ``source`` and would fetch the label.
                        if key == "source" and entry.get("url"):
                            continue
                        entry.setdefault(key, value)
                if not base_url:
                    continue
                for key in ("source", "url"):
                    value = entry.get(key)
                    if isinstance(value, str) and _is_relative_ref(value):
                        entry[key] = urllib.parse.urljoin(base_url, value)

        if cacheable and fastcache.enabled() and "signature" not in data:
            fastcache.get(cache_key, 60.0, lambda: data)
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
        try:
            payload = _read_bytes(url, timeout=HTTP_TIMEOUT,
                                  retries=HTTP_RETRIES,
                                  max_bytes=_max_download_bytes(),
                                  headers=self._headers_for(url))
        except _DownloadError as exc:
            raise RegistryError(str(exc)) from exc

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

    def download_package_to_file(
        self,
        url: str,
        dest: Path | str,
        expected_sha256: str = "",
        signature: Any = None,
        jobs: int = 4,
        progress: Any = None,
    ) -> Path:
        """Stream a package archive to ``dest`` on disk, verifying checksum and
        (optionally) Ed25519 signature fail-closed.

        Uses :func:`download_parallel` for large archives (HTTP Range requests
        fetched concurrently, reassembled in order) and falls back to single
        stream for small files or servers without ``Accept-Ranges``. Never
        buffers the whole payload in memory — safe for multi-GB model
        checkpoints."""
        destination = Path(dest)
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            _download_parallel(
                url, destination,
                expected_hash=expected_sha256,
                timeout=HTTP_TIMEOUT,
                retries=HTTP_RETRIES,
                max_bytes=_max_download_bytes(),
                headers=self._headers_for(url),
                jobs=jobs,
                progress=progress,
            )
        except _DownloadError as exc:
            raise RegistryError(str(exc)) from exc

        # Per-package signature: defense-in-depth on top of the signed index.
        # Verify via memory-mapped file so multi-GB checkpoints don't OOM.
        if signature is not None:
            sig_b64 = signature.get("value", "") if isinstance(signature, dict) else str(signature)
            pub_b64 = signature.get("public_key", "") if isinstance(signature, dict) else ""
            if not sig_b64 or not pub_b64:
                destination.unlink(missing_ok=True)
                raise RegistrySignatureError(
                    f"package {url!r} has malformed signature block")
            if not verify_signature_file(destination, sig_b64, pub_b64):
                destination.unlink(missing_ok=True)
                raise RegistrySignatureError(f"package {url!r} signature rejected")

        return destination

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
                # Filter out build dirs, caches, venvs, and stale metadata
                dirs[:] = [d for d in dirs if d not in {
                    ".git", ".novium", "dist", "build", "target",
                    "__pycache__", "node_modules", ".venv",
                    ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis",
                    ".coverage", "egg-info", ".egg-info",
                } and not d.startswith("build-") and not d.endswith(".egg-info")]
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
        # A published index may be served over HTTP; drop any cached copy so
        # the next command sees the new package immediately.
        from . import fastcache

        fastcache.invalidate_prefix("registry-index:v1:")
        return meta

    @staticmethod
    def publish_remote(project_dir: Path, base_url: str, token: str = "",
                       version_override: str | None = None,
                       sign_key: str = "", publisher: str = "") -> dict[str, Any]:
        """Publish to a ``nupm share serve --allow-upload`` server.

        Stages a local publish, uploads the ``.nupkg`` archive and then
        the index (last, so readers never see an entry whose archive is
        missing) via the server's token-authenticated ``/upload``
        endpoint. Package URLs in the uploaded index are rewritten to
        bare archive file names, which the registry client resolves
        against the index location.
        """
        from . import share as _share

        base = base_url.rstrip("/")
        with tempfile.TemporaryDirectory(prefix="nupm-publish-") as td:
            stage = Path(td)
            meta = PackageRegistry.publish_local(
                project_dir, stage, version_override=version_override,
                sign_key=sign_key, publisher=publisher)
            archive_path = stage / "pkgs" / f"{meta['name']}-{meta['version']}.nupkg"
            index = json.loads((stage / "registry.json").read_text(encoding="utf-8"))
            for versions in (index.get("packages") or {}).values():
                if not isinstance(versions, dict):
                    continue
                for entry in versions.values():
                    if not isinstance(entry, dict):
                        continue
                    url = str(entry.get("url", ""))
                    if url.startswith("file:"):
                        entry["url"] = Path(urllib.request.url2pathname(
                            urllib.parse.urlparse(url).path)).name

            def _upload(name: str, data: bytes) -> None:
                headers = {_share._NAME_HEADER: name}
                if token:
                    headers[_share._TOKEN_HEADER] = token
                request = urllib.request.Request(
                    f"{base}/upload", data=data, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=60) as response:
                    response.read()

            _upload(archive_path.name, archive_path.read_bytes())
            _upload("registry.json",
                    (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8"))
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

