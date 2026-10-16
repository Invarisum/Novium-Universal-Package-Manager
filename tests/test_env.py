"""Tests for isolated environment materialization (Pillar 3)."""
import json
import tempfile
import unittest
from pathlib import Path

from nupm.cli import main
from nupm.env import EnvironmentManager, apply_to_environ
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class TestEnvironmentManager(unittest.TestCase):
    def _project(self, td: str) -> Path:
        p = Path(td)
        NoviumManifest(name="envdemo", version="1.0.0").save(p)
        lock = Lockfile()
        lock.packages["pylib"] = LockEntry(name="pylib", version=SemVer(1, 0, 0),
                                           kind="python", source="s", checksum="c")
        lock.save(p)
        # A python package store with a bin/ directory the env must expose.
        (p / ".novium" / "packages" / "pylib" / "1.0.0" / "bin").mkdir(parents=True)
        return p

    def test_create_writes_descriptor_and_activators(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._project(td)
            mgr = EnvironmentManager(p)
            desc, written = mgr.create(venv=False)
            env_dir = p / ".novium" / "env"
            for name in ("env.json", "activate.ps1", "activate.sh", "activate.cmd"):
                self.assertTrue((env_dir / name).is_file(), name)
            self.assertEqual(len(written), 4)

            d = desc.to_dict()
            self.assertIn("PATH", d["prepend"])
            self.assertTrue(any("bin" in part for part in d["prepend"]["PATH"]))
            self.assertIn("PYTHONPATH", d["prepend"])

    def test_descriptor_is_reloadable_and_applies_to_environ(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._project(td)
            EnvironmentManager(p).create(venv=False)
            d = EnvironmentManager(p).load_descriptor()
            self.assertIsNotNone(d)
            env = apply_to_environ(d, base={})
            self.assertEqual(env["NOVIUM_ENV_ACTIVE"], "1")
            self.assertIn("bin", env["PATH"])
            self.assertTrue(env["NOVIUM_PROJECT_DIR"])

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._project(td)
            _, written = EnvironmentManager(p).create(venv=False, dry_run=True)
            self.assertEqual(written, [])
            self.assertFalse((p / ".novium" / "env").exists())

    def test_clean_removes_environment(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._project(td)
            mgr = EnvironmentManager(p)
            mgr.create(venv=False)
            self.assertTrue(mgr.clean())
            self.assertFalse((p / ".novium" / "env").exists())
            self.assertFalse(mgr.clean())

    def test_cli_env_lifecycle(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._project(td)
            self.assertEqual(main(["env", "create", "--path", str(p)]), 0)
            self.assertTrue((p / ".novium" / "env" / "env.json").is_file())
            self.assertEqual(main(["env", "show", "--path", str(p)]), 0)
            self.assertEqual(main(["env", "activate", "--path", str(p)]), 0)
            self.assertEqual(main(["env", "clean", "--path", str(p)]), 0)
            self.assertFalse((p / ".novium" / "env").exists())


if __name__ == "__main__":
    unittest.main()
