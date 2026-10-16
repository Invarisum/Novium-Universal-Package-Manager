import json
import os
import tempfile
import unittest
from pathlib import Path

from nupm.cli import main
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class TestCli(unittest.TestCase):
    def test_cli_init_and_pack(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            rc = main(["init", "sample-app", "--path", str(p), "--kind", "lang"])
            self.assertEqual(rc, 0)
            self.assertTrue((p / "novium.json").is_file())

            rc_pack = main(["pack", str(p), "--out", str(p / "dist")])
            self.assertEqual(rc_pack, 0)
            dist_files = list((p / "dist").glob("*.nupkg"))
            self.assertEqual(len(dist_files), 1)

    def test_cli_tree_and_why_and_verify(self):
        with tempfile.TemporaryDirectory() as td:
            old_cwd = os.getcwd()
            try:
                os.chdir(td)
                p = Path(td)
                # Create manifest
                m = NoviumManifest(name="tree-app", version="1.0.0")
                m.dependencies["std-math"] = "^1.0.0"
                m.save(p)

                # Create lockfile
                lock = Lockfile()
                lock.packages["std-math"] = LockEntry(
                    name="std-math",
                    version=SemVer(1, 0, 0),
                    kind="lang",
                    source="local",
                    checksum="sha_math",
                    dependencies={"std-core": "^1.0.0"},
                )
                lock.packages["std-core"] = LockEntry(
                    name="std-core",
                    version=SemVer(1, 0, 0),
                    kind="lang",
                    source="local",
                    checksum="sha_core",
                    dependencies={},
                )
                lock.save(p)

                # Test tree
                rc_tree = main(["tree"])
                self.assertEqual(rc_tree, 0)

                # Test why
                rc_why_direct = main(["why", "std-math"])
                self.assertEqual(rc_why_direct, 0)

                rc_why_transitive = main(["why", "std-core"])
                self.assertEqual(rc_why_transitive, 0)

                rc_why_unknown = main(["why", "unknown-pkg"])
                self.assertEqual(rc_why_unknown, 1)

                # Test info from lockfile
                rc_info = main(["info", "std-math"])
                self.assertEqual(rc_info, 0)

                # Create package directory to test verify
                pkg_dir = p / ".novium" / "packages" / "std-math" / "1.0.0"
                pkg_dir.mkdir(parents=True, exist_ok=True)
                (pkg_dir / ".novium-package.json").write_text(
                    json.dumps({"name": "std-math", "version": "1.0.0", "kind": "lang", "checksum": "sha_math"}),
                    encoding="utf-8",
                )

                pkg_core_dir = p / ".novium" / "packages" / "std-core" / "1.0.0"
                pkg_core_dir.mkdir(parents=True, exist_ok=True)
                (pkg_core_dir / ".novium-package.json").write_text(
                    json.dumps({"name": "std-core", "version": "1.0.0", "kind": "lang", "checksum": "sha_core"}),
                    encoding="utf-8",
                )

                rc_verify = main(["verify"])
                self.assertEqual(rc_verify, 0)

                # Test clean
                rc_clean = main(["clean"])
                self.assertEqual(rc_clean, 0)
                self.assertFalse(pkg_dir.exists())

                # Test clean --all
                rc_clean_all = main(["clean", "--all"])
                self.assertEqual(rc_clean_all, 0)
                self.assertFalse((p / "novium.lock.json").exists())

            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
