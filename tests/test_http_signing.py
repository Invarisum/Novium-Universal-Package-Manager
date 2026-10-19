"""End-to-end supply-chain test over the real embedded HTTP registry.

Unlike ``test_signing.py`` (which exercises the crypto primitives and the
file:// path), this drives the full loop through ``RegistryHTTPServer``:
publish -> sign index -> authenticate over HTTP -> download -> verify checksum
and per-package signature, plus the fail-closed cases (unsigned index, tampered
index, corrupted artifact).
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from nupm import signing
from nupm.registry import (
    PackageRegistry,
    RegistryHTTPServer,
    RegistrySignatureError,
    _make_registry_handler,
)
from nupm.security import SecurityError
from nupm.signing import TrustStore, generate_keypair, sign_index

HAVE_CRYPTO = signing.crypto_available()
requires_crypto = unittest.skipUnless(HAVE_CRYPTO, "cryptography not installed")


def _write_project(root: Path, name: str = "acme", version: str = "1.0.0") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "novium.json").write_text(
        json.dumps({"name": name, "version": version, "kind": "lang"}),
        encoding="utf-8",
    )
    (root / "payload.txt").write_text("hello-novium\n", encoding="utf-8")
    return root


class _HTTPRegistry:
    """Context manager: serve ``reg_dir`` on an ephemeral port in a thread."""

    def __init__(self, reg_dir: Path):
        self.reg_dir = reg_dir

        class _QuietHandler(_make_registry_handler(reg_dir)):
            def log_message(self, *args):  # keep test output clean
                pass

        self.httpd = RegistryHTTPServer(("127.0.0.1", 0), _QuietHandler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)
        return False

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}/{path}"


@requires_crypto
class TestHttpSignedRegistryEndToEnd(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _publish(self, reg_dir: Path, sign_key: str = "") -> dict:
        src = _write_project(self.td / "src")
        return PackageRegistry.publish_local(src, reg_dir, sign_key=sign_key)

    def _sign_index(self, reg_dir: Path, kp, publisher: str = "acme") -> None:
        index_file = reg_dir / "registry.json"
        data = json.loads(index_file.read_text(encoding="utf-8"))
        signed = sign_index(data, kp.private_key, publisher=publisher)
        index_file.write_text(json.dumps(signed, indent=2, sort_keys=True), encoding="utf-8")

    def test_publish_sign_authenticate_download(self):
        reg_dir = self.td / "reg"
        kp = generate_keypair()
        self._publish(reg_dir, sign_key=kp.private_key)
        self._sign_index(reg_dir, kp)

        with _HTTPRegistry(reg_dir) as srv:
            store = TrustStore(self.td / "trust.json")
            reg = PackageRegistry(srv.url("registry.json"),
                                  trust_store=store, require_signature=True)
            index = reg.load_index()
            meta = index["packages"]["acme"]["1.0.0"]

            payload = reg.download_package(
                srv.url("pkgs/acme-1.0.0.nupkg"), expected_sha256=meta["sha256"])
            self.assertIn(b"novium", payload)

            # Per-package signature (defense-in-depth) verifies against the pin.
            signed_payload = reg.download_package(
                srv.url("pkgs/acme-1.0.0.nupkg"),
                expected_sha256=meta["sha256"],
                signature=meta.get("signature"))
            self.assertEqual(signed_payload, payload)

    def test_unsigned_index_rejected_over_http(self):
        reg_dir = self.td / "reg"
        self._publish(reg_dir)  # index not signed
        with _HTTPRegistry(reg_dir) as srv:
            reg = PackageRegistry(srv.url("registry.json"),
                                  trust_store=TrustStore(self.td / "t.json"),
                                  require_signature=True)
            with self.assertRaises(RegistrySignatureError):
                reg.load_index()

    def test_tampered_served_index_rejected(self):
        reg_dir = self.td / "reg"
        kp = generate_keypair()
        self._publish(reg_dir, sign_key=kp.private_key)
        self._sign_index(reg_dir, kp)

        index_file = reg_dir / "registry.json"
        data = json.loads(index_file.read_text(encoding="utf-8"))
        data["packages"]["acme"]["1.0.0"]["sha256"] = "evil"
        index_file.write_text(json.dumps(data), encoding="utf-8")

        with _HTTPRegistry(reg_dir) as srv:
            reg = PackageRegistry(srv.url("registry.json"),
                                  trust_store=TrustStore(self.td / "t.json"),
                                  require_signature=True)
            with self.assertRaises(RegistrySignatureError):
                reg.load_index()

    def test_corrupted_artifact_fails_checksum(self):
        reg_dir = self.td / "reg"
        kp = generate_keypair()
        self._publish(reg_dir)
        self._sign_index(reg_dir, kp)
        with _HTTPRegistry(reg_dir) as srv:
            reg = PackageRegistry(srv.url("registry.json"),
                                  trust_store=TrustStore(self.td / "t.json"),
                                  require_signature=True)
            reg.load_index()
            with self.assertRaises(SecurityError):
                reg.download_package(srv.url("pkgs/acme-1.0.0.nupkg"),
                                     expected_sha256="0" * 64)


if __name__ == "__main__":
    unittest.main()
