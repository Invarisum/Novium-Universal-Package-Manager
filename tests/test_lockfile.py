"""Tests for deterministic, self-verifying lockfiles (Pillar 2)."""
import json
import tempfile
import unittest
from pathlib import Path

from nupm.cli import main
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import SemVer
from nupm.platform_tag import host_platform


def _lock():
    lf = Lockfile()
    lf.packages["a"] = LockEntry(name="a", version=SemVer(1, 0, 0), kind="lang",
                                 source="s", checksum="c1")
    lf.packages["b"] = LockEntry(name="b", version=SemVer(2, 1, 0), kind="cabi",
                                 source="t", checksum="c2",
                                 dependencies={"a": "^1.0.0"})
    return lf


class TestDeterministicLockfile(unittest.TestCase):
    def test_content_hash_is_timestamp_independent(self):
        a = _lock()
        b = _lock()
        b.generated_at = "2099-01-01T00:00:00+00:00"
        self.assertEqual(a.compute_content_hash(), b.compute_content_hash())
        # Default output is deterministic: no wall-clock stamp, so byte-identical.
        self.assertEqual(a.to_json(), b.to_json())
        # A timestamp can still be opted into explicitly.
        self.assertNotEqual(a.to_json(reproducible=False),
                            b.to_json(reproducible=False))
        # The schema version is stamped on save.
        self.assertEqual(a.version, 2)

    def test_content_hash_tracks_pins(self):
        a = _lock()
        b = _lock()
        b.packages["a"].version = SemVer(2, 0, 0)
        self.assertNotEqual(a.compute_content_hash(), b.compute_content_hash())

    def test_save_roundtrip_is_verifiable_and_marks_host(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _lock().save(p)
            loaded = Lockfile.load(p)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.verify_content_hash(), [])
            self.assertEqual(loaded.verify_checksums(), [])
            self.assertEqual(loaded.platform, host_platform())
            self.assertTrue(loaded.arch)

    def test_tampered_lockfile_fails_content_hash(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _lock().save(p)
            f = p / "novium.lock.json"
            data = json.loads(f.read_text(encoding="utf-8"))
            data["packages"]["a"]["version"] = "9.9.9"  # tamper, keep stale hash
            f.write_text(json.dumps(data), encoding="utf-8")
            loaded = Lockfile.load(f)
            problems = loaded.verify_content_hash()
            self.assertTrue(problems)
            self.assertIn("mismatch", problems[0].lower())

    def test_cli_lock_verify_and_hash(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _lock().save(p)
            self.assertEqual(main(["lock", "verify", "--path", str(p)]), 0)
            self.assertEqual(main(["lock", "hash", "--path", str(p)]), 0)
            self.assertEqual(main(["lock", "show", "--path", str(p)]), 0)
            # Corrupt it -> verify must fail.
            f = p / "novium.lock.json"
            data = json.loads(f.read_text(encoding="utf-8"))
            data["packages"]["b"]["checksum"] = ""
            f.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(main(["lock", "verify", "--path", str(p)]), 1)


if __name__ == "__main__":
    unittest.main()
