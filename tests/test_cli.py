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


class TestInstallFamilyAlias(unittest.TestCase):
    """`nupm i compiler` installs the AI compiler as a versioned toolchain."""

    def _workspace(self, version="1.2.3"):
        td = tempfile.mkdtemp(prefix="nupm-i-compiler-")
        root = Path(td)
        member = root / "tiny"
        member.mkdir()
        (member / "novium.json").write_text(json.dumps({
            "name": "novium-compiler", "version": version, "kind": "compiler",
        }), encoding="utf-8")
        (root / "novium.workspace.json").write_text(json.dumps({
            "workspace": "test", "version": "1.0.0",
            "members": {"aicompiler": {"path": "tiny", "version": version,
                                       "role": "AI compiler"}},
        }), encoding="utf-8")
        return root

    def _install(self, verb, version="1.2.3"):
        root = self._workspace(version)
        old_cwd, old_rt = os.getcwd(), os.environ.get("NOVIUM_RUNTIMES_DIR")
        os.environ["NOVIUM_RUNTIMES_DIR"] = str(root / "runtimes")
        try:
            os.chdir(root)
            rc = main([verb, "compiler"])
            from nupm.runtime import get_active_runtime
            active = get_active_runtime()
        finally:
            os.chdir(old_cwd)
            if old_rt is None:
                os.environ.pop("NOVIUM_RUNTIMES_DIR", None)
            else:
                os.environ["NOVIUM_RUNTIMES_DIR"] = old_rt
        return rc, active

    def test_i_compiler(self):
        rc, active = self._install("i")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(active)
        self.assertEqual(active.kind, "compiler")
        self.assertEqual(active.name, "novium-compiler")
        self.assertEqual(str(active.version), "1.2.3")

    def test_install_compiler(self):
        rc, active = self._install("install", version="2.0.0")
        self.assertEqual(rc, 0)
        self.assertIsNotNone(active)
        self.assertEqual(str(active.version), "2.0.0")


class TestLazyProtocol(unittest.TestCase):
    def test_lazy_repr_and_call(self):
        from nupm.cli import _LazyCommand

        lazy = _LazyCommand("nupm.ux", "flag")
        self.assertIn("nupm.ux:flag", repr(lazy))

    def test_module_dir_includes_lazy_names(self):
        import nupm.cli as cli_mod

        names = dir(cli_mod)
        self.assertIn("main", names)

    def test_module_getattr_unknown_raises(self):
        import nupm.cli as cli_mod

        with self.assertRaises(AttributeError):
            cli_mod.__getattr__("definitely_not_a_lazy_name_xyz")

    def test_json_requested_variants(self):
        from unittest import mock

        from nupm.cli import _json_requested

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(_json_requested(["--json", "doctor"]))
            self.assertFalse(_json_requested(["doctor"]))
        with mock.patch.dict(os.environ, {"NOVIUM_JSON": "1"}, clear=True):
            self.assertTrue(_json_requested(["doctor"]))
        with mock.patch.dict(os.environ, {"NOVIUM_JSON": "0"}, clear=True):
            self.assertFalse(_json_requested(["doctor"]))

    def test_json_error_envelope_shape(self):
        import io
        from contextlib import redirect_stderr

        from nupm.cli import _json_error

        err = io.StringIO()
        with redirect_stderr(err):
            _json_error("boom", exit_code=2, command="doctor")
        payload = json.loads(err.getvalue().strip())
        self.assertEqual(payload, {"error": "boom", "exit_code": 2,
                                    "command": "doctor"})


if __name__ == "__main__":
    unittest.main()
