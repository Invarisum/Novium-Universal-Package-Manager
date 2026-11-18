"""Regression tests for install-engine bugs found while raising coverage."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.install import execute_install
from nupm.manifest import NoviumManifest

REPO = Path(__file__).resolve().parent.parent
REGISTRY = REPO / "registry" / "registry.json"


class TestResolutionCacheStability(unittest.TestCase):
    def test_cache_key_ignores_locally_cached_packages(self):
        """Repeat installs must reuse one plan file as the cache grows."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj"
            proj.mkdir()
            manifest = NoviumManifest(name="cache-demo", version="1.0.0")
            manifest.dependencies["hello-novium"] = "^1.0.0"
            manifest.save(proj)
            env = mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(root / "cache")})
            env.start()
            self.addCleanup(env.stop)
            with mock.patch("nupm.install.load_config", return_value={}), \
                 contextlib.redirect_stdout(io.StringIO()):
                rc1 = execute_install(proj, registry_url=str(REGISTRY), jobs=1,
                                      skip_fast_path=True)
                first = sorted(
                    p.name for p in (proj / ".novium" / "resolution-cache").glob("*.json"))
                rc2 = execute_install(proj, registry_url=str(REGISTRY), jobs=1,
                                      skip_fast_path=True)
                second = sorted(
                    p.name for p in (proj / ".novium" / "resolution-cache").glob("*.json"))
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            self.assertTrue(first, "expected a cached resolution plan .json file")
            self.assertTrue(all(":" not in name for name in first),
                            "cache filenames must be filesystem-safe on Windows")
            self.assertEqual(first, second,
                             "cache growth must not invalidate the resolution cache key")


if __name__ == "__main__":
    unittest.main()
