"""Ed25519 signing, TOFU trust, and fail-closed registry verification (P0)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from nupm import signing
from nupm.cli import main
from nupm.registry import PackageRegistry, RegistryError
from nupm.signing import (
    TrustError,
    TrustStore,
    generate_keypair,
    sign_bytes,
    sign_index,
    verify_bytes,
    verify_index_signature,
    verify_package_signature,
)

HAVE_CRYPTO = signing.crypto_available()
requires_crypto = unittest.skipUnless(HAVE_CRYPTO, "cryptography not installed")


def _package_sig(payload: bytes, kp, publisher: str) -> dict:
    return {
        "algo": "ed25519",
        "key_id": kp.key_id,
        "publisher": publisher,
        "public_key": kp.public_key,
        "value": sign_bytes(payload, kp.private_key),
    }


@requires_crypto
class TestSignVerify(unittest.TestCase):
    def test_bytes_roundtrip_and_tamper(self):
        kp = generate_keypair()
        data = b"hello"
        sig = sign_bytes(data, kp.private_key)
        self.assertTrue(verify_bytes(data, sig, kp.public_key))
        self.assertFalse(verify_bytes(b"hello!", sig, kp.public_key))

    def test_index_roundtrip_and_tamper(self):
        kp = generate_keypair()
        index = {"registry_version": "1.0", "packages": {"a": {"1.0.0": {"sha256": "x"}}}}
        signed = sign_index(index, kp.private_key, publisher="acme")
        self.assertTrue(verify_index_signature(signed)[0])
        signed["packages"]["a"]["1.0.0"]["sha256"] = "tampered"
        ok, reason = verify_index_signature(signed)
        self.assertFalse(ok)
        self.assertIn("does not verify", reason)

    def test_package_signature(self):
        kp = generate_keypair()
        payload = b"archive-bytes"
        sig = _package_sig(payload, kp, "acme")
        self.assertTrue(verify_package_signature(payload, sig)[0])
        self.assertFalse(verify_package_signature(b"other", sig)[0])


@requires_crypto
class TestTrustStore(unittest.TestCase):
    def test_tofu_pins_and_detects_key_change(self):
        with tempfile.TemporaryDirectory() as td:
            store = TrustStore(Path(td) / "trust.json")
            kp = generate_keypair()
            store.check("acme", kp.key_id, kp.public_key)   # first use -> pin
            store.check("acme", kp.key_id, kp.public_key)   # same -> ok
            other = generate_keypair()
            with self.assertRaises(TrustError):
                store.check("acme", other.key_id, other.public_key)

    def test_key_id_must_match_key(self):
        with tempfile.TemporaryDirectory() as td:
            store = TrustStore(Path(td) / "trust.json")
            kp = generate_keypair()
            with self.assertRaises(TrustError):
                store.check("acme", "ed25519:deadbeef", kp.public_key)

    def test_pin_publisher_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trust.json"
            kp = generate_keypair()
            TrustStore(path).pin_publisher("acme", kp.public_key)
            reloaded = TrustStore(path)
            self.assertEqual(reloaded.pinned_key("acme"), kp.key_id)

    def test_rotate_replaces_pin_and_refuses_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            store = TrustStore(Path(td) / "trust.json")
            old = generate_keypair()
            new = generate_keypair()
            store.pin_publisher("acme", old.public_key)

            prev, current = store.rotate_publisher("acme", new.public_key)
            self.assertEqual(prev, old.key_id)
            self.assertEqual(current, new.key_id)
            self.assertEqual(store.pinned_key("acme"), new.key_id)

            # The rotated-in key is now accepted; the old key is refused.
            store.check("acme", new.key_id, new.public_key)
            with self.assertRaises(TrustError):
                store.check("acme", old.key_id, old.public_key)

            with self.assertRaises(TrustError):
                store.rotate_publisher("ghost", new.public_key)


@requires_crypto
class TestRegistryFailClosed(unittest.TestCase):
    def _signed_registry(self, td: Path, kp, publisher="acme") -> Path:
        reg_dir = td / "reg"
        reg_dir.mkdir()
        index = {"registry_version": "1.0", "packages": {"a": {"1.0.0": {"sha256": "x"}}}}
        signed = sign_index(index, kp.private_key, publisher=publisher)
        (reg_dir / "registry.json").write_text(json.dumps(signed), encoding="utf-8")
        return reg_dir / "registry.json"

    def test_unsigned_rejected_when_required(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "registry.json"
            f.write_text(json.dumps({"packages": {}}), encoding="utf-8")
            reg = PackageRegistry(f.as_uri(), require_signature=True)
            with self.assertRaises(RegistryError):
                reg.load_index()

    def test_signed_index_accepted_with_trust(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            kp = generate_keypair()
            f = self._signed_registry(td, kp)
            store = TrustStore(td / "trust.json")
            reg = PackageRegistry(f.as_uri(), trust_store=store, require_signature=True)
            self.assertIn("a", reg.load_index()["packages"])

    def test_tampered_signed_index_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            kp = generate_keypair()
            f = self._signed_registry(td, kp)
            data = json.loads(f.read_text(encoding="utf-8"))
            data["packages"]["a"]["1.0.0"]["sha256"] = "evil"
            f.write_text(json.dumps(data), encoding="utf-8")
            reg = PackageRegistry(f.as_uri(), trust_store=TrustStore(td / "t.json"),
                                  require_signature=True)
            with self.assertRaises(RegistryError):
                reg.load_index()


@requires_crypto
class TestSigningCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self._old = os.environ.get("NOVIUM_TRUST_STORE")
        os.environ["NOVIUM_TRUST_STORE"] = str(self.td / "trust.json")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("NOVIUM_TRUST_STORE", None)
        else:
            os.environ["NOVIUM_TRUST_STORE"] = self._old
        self._td.cleanup()

    def test_keygen_sign_and_verify_flow(self):
        self.assertEqual(main(["keygen", "--out", str(self.td)]), 0)
        key_file = self.td / "novium-signing.key"
        self.assertTrue(key_file.is_file())

        reg_dir = self.td / "reg"
        reg_dir.mkdir()
        (reg_dir / "registry.json").write_text(
            json.dumps({"registry_version": "1.0", "packages": {}}), encoding="utf-8")
        self.assertEqual(main(["sign-index", "--registry-dir", str(reg_dir),
                               "--key", str(key_file), "--publisher", "acme"]), 0)

        # trust add pins the publisher, then require-signature load succeeds.
        pub = (self.td / "novium-signing.pub").read_text(encoding="utf-8").strip()
        self.assertEqual(main(["trust", "add", "acme", pub]), 0)
        reg = PackageRegistry((reg_dir / "registry.json").as_uri(),
                              trust_store=signing.default_trust_store(),
                              require_signature=True)
        self.assertIsInstance(reg.load_index(), dict)

    def test_trust_list_and_remove(self):
        self.assertEqual(main(["trust", "list"]), 0)
        kp = generate_keypair()
        self.assertEqual(main(["trust", "add", "acme", kp.public_key]), 0)
        self.assertEqual(main(["trust", "remove", "acme"]), 0)

    def test_trust_rotate_cli(self):
        first = generate_keypair()
        second = generate_keypair()
        self.assertEqual(main(["trust", "add", "acme", first.public_key]), 0)
        self.assertEqual(main(["trust", "rotate", "acme", second.public_key]), 0)
        store = signing.default_trust_store()
        self.assertEqual(store.pinned_key("acme"), second.key_id)
        # Rotating an unknown publisher is refused (exit 1), never silently pinned.
        self.assertEqual(main(["trust", "rotate", "ghost", second.public_key]), 1)


if __name__ == "__main__":
    unittest.main()
