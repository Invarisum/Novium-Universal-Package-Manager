"""Focused coverage for install-engine helpers and update paths."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import install
from nupm.lockfile import Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.resolver import ResolvedNode


class TestGlobalLock(unittest.TestCase):
    def tearDown(self):
        install.GLOBAL_OP_LOCK_PATH = None

    def test_default_cache_root_used_when_no_env(self):
        install.GLOBAL_OP_LOCK_PATH = None
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch("nupm.cache.PackageCache.default_cache_root",
                        return_value=Path("C:/cache")):
            self.assertEqual(install._resolve_global_op_lock_path(),
                             Path("C:/cache/.novium-operation.lock"))

    def test_lock_failure_returns_none(self):
        with mock.patch.object(install, "FileLock", side_effect=OSError("denied")):
            self.assertIsNone(install._global_op_lock())


class TestCheckForUpdates(unittest.TestCase):
    def test_empty_lock_json_output(self):
        with tempfile.TemporaryDirectory() as td:
            import contextlib
            import io

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = install.check_for_updates(Path(td), json_out=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["updated"], [])

    def test_signing_options_build_trust_store(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            lock = Lockfile()
            from nupm.lockfile import LockEntry
            lock.packages["old"] = LockEntry(
                name="old", version=SemVer(1, 0, 0), kind="lang",
                source="x", checksum="c")
            lock.save(p)
            trust = mock.Mock()
            with mock.patch("nupm.signing.default_trust_store", return_value=trust), \
             mock.patch.object(install, "_load_registry_index", return_value={}):
                rc = install.check_for_updates(p, publisher_key="PUB")
            self.assertEqual(rc, 0)
            trust.pin_key.assert_called_once_with("PUB")

    def test_skips_missing_and_current_packages(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            lock = Lockfile()
            from nupm.lockfile import LockEntry
            lock.packages["old"] = LockEntry(
                name="old", version=SemVer(2, 0, 0), kind="lang",
                source="x", checksum="c")
            lock.save(p)
            with mock.patch.object(install, "_load_registry_index", return_value={
                "old": {"1.0.0": {"kind": "lang", "source": "x"}},
            }):
                rc = install.check_for_updates(p)
            self.assertEqual(rc, 0)


class TestNodeArtifact(unittest.TestCase):
    def _node(self, options):
        return ResolvedNode(name="a", version=SemVer(1, 0, 0), kind="lang",
                            source="fallback.nupkg", checksum="c", options=options)

    def test_target_specific_artifact(self):
        node = self._node({"artifacts": [
            {"url": "generic.nupkg", "sha256": "g", "platform": "any"},
            {"url": "n1.nupkg", "sha256": "n", "platform": "any",
             "target": "novium_n1"},
        ]})
        art = install._node_artifact(node, True, target="novium_n1")
        self.assertIn("n1.nupkg", art["url"])

    def test_no_compatible_artifact(self):
        node = self._node({"artifacts": [{"url": "x.nupkg", "sha256": "x",
                                          "source": True, "target": "other"}]})
        art = install._node_artifact(node, True, target="novium_n1")
        self.assertFalse(art["source"])
        self.assertIn("no compatible", art["reason"])

    def test_declared_source_fallback(self):
        self.assertEqual(install._node_artifact(self._node({}), True)["url"],
                         "fallback.nupkg")


class TestDownloadRetry(unittest.TestCase):
    def test_retries_then_succeeds(self):
        registry = mock.Mock()
        registry.download_package_to_file.side_effect = [
            RuntimeError("flaky"), Path("ok.nupkg")]
        path = install._download_with_retry(registry, "url", Path("dest"),
                                            retries=2, delay=0)
        self.assertEqual(path, Path("ok.nupkg"))
        self.assertEqual(registry.download_package_to_file.call_count, 2)

    def test_all_retries_fail(self):
        registry = mock.Mock()
        registry.download_package_to_file.side_effect = RuntimeError("down")
        with self.assertRaises(RuntimeError):
            install._download_with_retry(registry, "url", Path("dest"),
                                         retries=2, delay=0)


if __name__ == "__main__":
    unittest.main()
