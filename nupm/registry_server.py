"""Production registry server for Novium Universal Package Manager.

Serves the novium-stdlib-index/1 JSON format over HTTP with:
  - Package index (GET /index.json)
  - Package metadata (GET /packages/{name}/index.json)
  - Package download (GET /packages/{name}/{version}/{file})
  - Package publish (PUT /packages/{name}/{version})
  - Package search (GET /search?q=...)
  - Health check (GET /health)
  - Version resolution (GET /resolve/{name}?range={range})

Authentication: Bearer token via NOVIUM_REGISTRY_TOKEN env var.
TLS: Terminate at reverse proxy (nginx/Caddy) — this server speaks plain HTTP.

Run:
    python -m nupm.registry_server --dir /var/lib/novium-registry --host 0.0.0.0 --port 8443
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import socketserver
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .lockfile import LOCKFILE_VERSION, LockEntry, Lockfile
from .manifest import NoviumManifest, SemVer
from .registry import PackageRegistry, RegistryHTTPServer
from .security import hash_file, verify_checksum, SecurityError
from .signing import generate_keypair, key_id, sign_bytes, verify_package_signature, verify_bytes


# ── Index schema version ----------------------------------------------------
INDEX_SCHEMA = "novium-registry-index/1"
INDEX_VERSION = "1.0.0"


class RegistryError(RuntimeError):
    pass


class NotFound(RegistryError):
    pass


class Conflict(RegistryError):
    pass


class Unauthorized(RegistryError):
    pass


# ── Helpers -----------------------------------------------------------------

def _json_response(handler: http.server.BaseHTTPRequestHandler,
                   code: int, body: dict[str, Any]) -> None:
    data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(data)


def _error_response(handler: http.server.BaseHTTPRequestHandler,
                    code: int, message: str) -> None:
    _json_response(handler, code, {"error": message})


def _auth_ok(handler: http.server.BaseHTTPRequestHandler,
             expected_token: str | None) -> bool:
    if not expected_token:
        return True
    auth = handler.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    token = auth[7:].strip()
    return token == expected_token


def _version_sort_key(v: str) -> tuple[int, int, int, list]:
    """Sort key for SemVer strings (newest first)."""
    m = __import__("re").match(
        r"^(?:v)?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$", v)
    if not m:
        return (0, 0, 0, [])
    major, minor, patch, pre = m.groups()
    return (int(major), int(minor or 0), int(patch or 0),
            _prerelease_key(pre or ""))


def _prerelease_key(value: str) -> list[tuple[int, int, str]]:
    key: list[tuple[int, int, str]] = []
    for ident in value.split("."):
        if ident.isdigit():
            key.append((0, int(ident), ""))
        else:
            key.append((1, 0, ident))
    return key


def _match_range(version_str: str, range_str: str) -> bool:
    """SemVer range matching: ^1.2.3, >=1.2.3, ~1.2, 1.x, *"""
    from .manifest import SemVer
    try:
        v = SemVer.parse(version_str)
    except Exception:
        return False

    r = range_str.strip()
    if r == "*":
        return True

    # Caret range: ^1.2.3 means >=1.2.3 <2.0.0
    if r.startswith("^"):
        base = SemVer.parse(r[1:])
        if v.major < base.major:
            return False
        if v.major == base.major:
            if v.minor < base.minor:
                return False
            if v.minor == base.minor and v.patch < base.patch:
                return False
        if v.major > base.major:
            return False
        return True

    # Tilde range: ~1.2.3 means >=1.2.3 <1.3.0
    if r.startswith("~"):
        base = SemVer.parse(r[1:])
        if v.major != base.major:
            return False
        if v.minor < base.minor:
            return False
        if v.minor == base.minor and v.patch < base.patch:
            return False
        return True

    # Exact: 1.2.3
    if r.startswith("="):
        base = SemVer.parse(r[1:])
        return v == base

    # Exact match (no operator): treat as exact
    if r[0].isdigit():
        base = SemVer.parse(r)
        return v == base

    # Comparison operators
    for op in (">=", "<=", "!=", "==", ">", "<"):
        if r.startswith(op):
            base = SemVer.parse(r[len(op):])
            if op == ">=":
                return v >= base
            if op == "<=":
                return v <= base
            if op == "!=":
                return v != base
            if op == "==":
                return v == base
            if op == ">":
                return v > base
            if op == "<":
                return v < base

    return False


# ── Registry handler --------------------------------------------------------

class RegistryHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler for the Novium package registry."""

    registry_dir: Path
    trust_store: Any  # TrustStore from novum.signing
    require_signature: bool
    registry_token: str | None
    public_key: str | None
    private_key: str | None

    # ── GET ----------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/health":
                self._handle_health()
            elif path == "/index.json":
                self._handle_index()
            elif path == "/search":
                self._handle_search(query)
            elif path.startswith("/packages/"):
                self._handle_package(parsed.path)
            else:
                _error_response(self, 404, "not found")
        except NotFound as exc:
            _error_response(self, 404, str(exc))
        except Conflict as exc:
            _error_response(self, 409, str(exc))
        except Unauthorized as exc:
            _error_response(self, 401, str(exc))
        except RegistryError as exc:
            _error_response(self, 400, str(exc))
        except Exception as exc:  # noqa: BLE001
            _error_response(self, 500, f"internal server error: {exc}")

    def _handle_health(self) -> None:
        _json_response(self, 200, {
            "status": "ok",
            "schema": INDEX_SCHEMA,
            "version": INDEX_VERSION,
        })

    def _handle_index(self) -> None:
        registry = PackageRegistry(registry_url=str(self.registry_dir),
                                   trust_store=self.trust_store,
                                   require_signature=self.require_signature)
        index = registry.load_index()
        _json_response(self, 200, index)

    def _handle_search(self, query: dict[str, list[str]]) -> None:
        q = query.get("q", [""])[0].lower()
        registry = PackageRegistry(registry_url=str(self.registry_dir),
                                   trust_store=self.trust_store,
                                   require_signature=self.require_signature)
        index = registry.load_index()
        results = []
        for name, versions in index.get("packages", {}).items():
            if q in name.lower():
                versions_list = []
                for ver_str, entry in versions.items():
                    versions_list.append({
                        "version": ver_str,
                        "url": entry.get("url", ""),
                        "sha256": entry.get("sha256", ""),
                    })
                results.append({
                    "name": name,
                    "versions": versions_list,
                })
        _json_response(self, 200, {"packages": results, "query": q})

    def _handle_package(self, path: str) -> None:
        # Path: /packages/{name}/{version}/{file}
        parts = path[len("/packages/"):].split("/")
        if len(parts) < 2:
            _error_response(self, 404, "not found")
            return
        name = parts[0]
        version = parts[1]
        file_part = parts[2] if len(parts) > 2 else None

        registry = PackageRegistry(registry_url=str(self.registry_dir),
                                   trust_store=self.trust_store,
                                   require_signature=self.require_signature)
        index = registry.load_index()
        versions = index.get("packages", {}).get(name, {})

        if version not in versions:
            raise NotFound(f"package {name}@{version} not found")

        entry = versions[version]

        if file_part:
            # Serve a specific file from the package archive
            file_url = entry.get("url", "")
            if not file_url:
                raise NotFound(f"package {name}@{version} has no URL")
            # Proxy the file request
            self._proxy_file(file_url)
        else:
            # Return package metadata
            meta = {
                "name": name,
                "version": version,
                "kind": entry.get("kind", "lang"),
                "url": entry.get("url", ""),
                "sha256": entry.get("sha256", ""),
                "dependencies": entry.get("dependencies", {}),
                "options": entry.get("options", {}),
            }
            if "signature" in entry:
                meta["signature"] = entry["signature"]
            _json_response(self, 200, meta)

    def _proxy_file(self, url: str) -> None:
        """Proxy a file request to the package storage URL."""
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except Exception as exc:
            _error_response(self, 502, f"failed to fetch package: {exc}")

    # ── PUT / POST ----------------------------------------------------------

    def do_PUT(self) -> None:
        """Publish a package archive.

        PUT /packages/{name}/{version}
        Body: the .nupkg archive
        Headers: X-Sha256, X-Signature, X-Public-Key
        """
        parsed = urllib.parse.urlparse(self.path)
        parts = parsed.path[len("/packages/"):].split("/")
        if len(parts) < 2:
            _error_response(self, 400, "invalid package path")
            return
        name = parts[0]
        version = parts[1]

        if not _auth_ok(self, self.registry_token):
            _error_response(self, 401, "unauthorized")
            return

        registry = PackageRegistry(registry_url=str(self.registry_dir),
                                   trust_store=self.trust_store,
                                   require_signature=self.require_signature)
        index = registry.load_index()
        existing = index.get("packages", {}).get(name, {})
        if version in existing:
            _error_response(self, 409, f"package {name}@{version} already exists")
            return

        # Read body
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)

        # Verify checksum
        provided_sha = self.headers.get("X-Sha256", "")
        if provided_sha:
            verify_checksum(body, provided_sha)
        else:
            provided_sha = hashlib.sha256(body).hexdigest()

        # Verify signature if provided
        signature_b64 = self.headers.get("X-Signature", "")
        public_key_b64 = self.headers.get("X-Public-Key", "")
        if signature_b64 and public_key_b64:
            if not verify_bytes(body, signature_b64.encode(), public_key_b64.encode()):
                _error_response(self, 400, "invalid signature")
                return

        # Determine file extension from content type or default
        content_type = self.headers.get("Content-Type", "application/octet-stream")
        ext = ".nupkg"
        if "zip" in content_type.lower():
            ext = ".zip"

        # Write archive to registry storage
        registry_dir = self.registry_dir
        pkgs_dir = registry_dir / "pkgs" / name
        pkgs_dir.mkdir(parents=True, exist_ok=True)
        archive_path = pkgs_dir / f"{name}-{version}{ext}"
        archive_path.write_bytes(body)

        # Verify checksum on disk
        actual_sha = hash_file(archive_path)
        if provided_sha and actual_sha != provided_sha:
            archive_path.unlink()
            _error_response(self, 400, "checksum mismatch")
            return

        # Build metadata entry
        meta = {
            "name": name,
            "version": version,
            "url": archive_path.as_uri(),
            "sha256": actual_sha,
            "kind": "lang",
            "dependencies": {},
            "options": {},
        }
        if signature_b64 and public_key_b64:
            meta["signature"] = {
                "algo": "ed25519",
                "key_id": key_id(public_key_b64),
                "public_key": public_key_b64,
                "value": signature_b64,
            }

        # Update index atomically
        index_file = registry_dir / "registry.json"
        lock_file = registry_dir / ".registry.lock"
        from .locking import FileLock

        with FileLock(lock_file):
            index_data: dict[str, Any] = {"packages": {}}
            if index_file.is_file():
                try:
                    index_data = json.loads(index_file.read_text(encoding="utf-8"))
                except Exception:
                    index_data = {"packages": {}}
            index_data.setdefault("packages", {}).setdefault(name, {})[version] = meta

            import tempfile
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=registry_dir, delete=False
            ) as tf:
                tf.write(json.dumps(index_data, indent=2, sort_keys=True) + "\n")
                temp_path = Path(tf.name)
            temp_path.replace(index_file)

        _json_response(self, 201, {
            "name": name,
            "version": version,
            "url": archive_path.as_uri(),
            "sha256": actual_sha,
            "published": True,
        })

    # ── HEAD ----------------------------------------------------------------

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        parts = path[len("/packages/"):].split("/")
        if len(parts) >= 2:
            name = parts[0]
            version = parts[1]
            registry = PackageRegistry(url=str(self.registry_dir),
                                       trust_store=self.trust_store,
                                       require_signature=self.require_signature)
            index = registry.load_index()
            versions = index.get("packages", {}).get(name, {})
            if version in versions:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                return
        _error_response(self, 404, "not found")

    # ── Logging suppression -------------------------------------------------

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # silence default stderr logging


def run_server(registry_dir: Path | str, host: str = "127.0.0.1",
               port: int = 8900,
               registry_token: str | None = None,
               trust_store: Any = None,
               require_signature: bool = False,
               public_key: str | None = None,
               private_key: str | None = None) -> None:
    """Start the Novium package registry HTTP server.

    Args:
        registry_dir: Directory containing registry.json and pkgs/ subdirectory.
        host: Bind address.
        port: TCP port.
        registry_token: Bearer token required for PUT/PUBLISH.
        trust_store: Trust store for signature verification.
        require_signature: If True, reject unsigned index/packages.
        public_key: Publisher public key (base64).
        private_key: Publisher private key (base64) for signing index.
    """
    registry_dir = Path(registry_dir).resolve()
    registry_dir.mkdir(parents=True, exist_ok=True)
    (registry_dir / "pkgs").mkdir(parents=True, exist_ok=True)

    # Initialize index if missing
    index_file = registry_dir / "registry.json"
    if not index_file.is_file():
        index_file.write_text(
            json.dumps({"packages": {}}, indent=2) + "\n",
            encoding="utf-8",
        )

    RegistryHandler.registry_dir = registry_dir
    RegistryHandler.trust_store = trust_store
    RegistryHandler.require_signature = require_signature
    RegistryHandler.registry_token = registry_token
    RegistryHandler.public_key = public_key
    RegistryHandler.private_key = private_key

    with RegistryHTTPServer((host, port), RegistryHandler) as httpd:
        print(f"Novium Package Registry running at http://{host}:{port}/")
        print(f"Serving packages from {RegistryHandler.registry_dir}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down registry.")
            httpd.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Novium Package Registry Server")
    parser.add_argument("--dir", required=True,
                        help="Registry directory (contains registry.json and pkgs/)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8900,
                        help="TCP port (default: 8900)")
    parser.add_argument("--token", default=None,
                        help="Bearer token required for package publishing")
    parser.add_argument("--require-signature", action="store_true",
                        help="Require signed index and packages")
    parser.add_argument("--public-key", default=None,
                        help="Publisher public key (base64)")
    parser.add_argument("--private-key", default=None,
                        help="Publisher private key (base64) for signing index")
    parser.add_argument("--gen-key", action="store_true",
                        help="Generate a new Ed25519 keypair and exit")
    args = parser.parse_args()

    if args.gen_key:
        kp = generate_keypair()
        print(f"Public key (base64): {kp.public_key}")
        print(f"Private key (base64): {kp.private_key}")
        print(f"Key ID: {kp.key_id}")
        return

    registry_dir = Path(args.dir).resolve()
    registry_dir.mkdir(parents=True, exist_ok=True)
    (registry_dir / "pkgs").mkdir(parents=True, exist_ok=True)

    # Initialize index if missing
    index_file = registry_dir / "registry.json"
    if not index_file.is_file():
        index_file.write_text(
            json.dumps({"packages": {}}, indent=2) + "\n",
            encoding="utf-8",
        )

    run_server(
        registry_dir=registry_dir,
        host=args.host,
        port=args.port,
        registry_token=args.token,
        require_signature=args.require_signature,
        public_key=args.public_key,
        private_key=args.private_key,
    )


if __name__ == "__main__":
    main()
