"""Search, dry-run/--json plans, and isolated-env run (feature additions)."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import nupm
from nupm import actions
from nupm.cli import main
from nupm.manifest import NoviumManifest

REPO = Path(__file__).resolve().parents[1]


def _run(argv, cwd: Path) -> tuple[int, str]:
    buf = io.StringIO()
    old = os.getcwd()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
    finally:
        os.chdir(old)
    return rc, buf.getvalue()


class TestSearch(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.reg = self.td / "registry.json"
        index = {
            "registry_version": "1.0",
            "packages": {
                "libcore": {
                    "0.1.0": {"name": "libcore", "kind": "lang",
                              "description": "core runtime", "tags": ["core"]},
                    "0.2.0": {"name": "libcore", "kind": "lang",
                              "description": "core runtime", "tags": ["core"]},
                },
                "gemma-2b": {
                    "1.0.0": {"name": "gemma-2b", "kind": "model",
                              "description": "Gemma 2B checkpoint"},
                },
            },
        }
        self.reg.write_text(json.dumps(index), encoding="utf-8")
        self.url = self.reg.as_uri()

    def tearDown(self):
        self._td.cleanup()

    def test_search_matches_and_sorts(self):
        rc, out = _run(["--registry", self.url, "search", "core"], self.td)
        self.assertEqual(rc, 0)
        self.assertIn("libcore", out)
        self.assertIn("0.2.0", out)  # newest first
        self.assertNotIn("gemma-2b", out)

    def test_search_json(self):
        rc, out = _run(["--registry", self.url, "search", "gemma", "--json"], self.td)
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["results"][0]["name"], "gemma-2b")
        self.assertEqual(data["results"][0]["latest"], "1.0.0")

    def test_search_empty_query_lists_all(self):
        rc, out = _run(["--registry", self.url, "search"], self.td)
        self.assertEqual(rc, 0)
        self.assertIn("2 package(s) found", out)


class TestDryRun(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.proj = self.td / "app"
        self.proj.mkdir()
        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        reg = self.td / "registry.json"
        reg.write_text(json.dumps({
            "registry_version": "1.0",
            "packages": {"libcore": {"0.1.0": {"name": "libcore", "kind": "lang",
                                               "checksum": "abc", "source": ""}}},
        }), encoding="utf-8")
        self.url = reg.as_uri()
        self._old_cache = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cache")

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache
        self._td.cleanup()

    def test_dry_run_writes_nothing(self):
        lock = self.proj / "novium.lock.json"
        rc, out = _run(["--registry", self.url, "install", "--dry-run"], self.proj)
        self.assertEqual(rc, 0)
        self.assertIn("Dry run", out)
        self.assertFalse(lock.exists(), "dry run must not write a lockfile")
        self.assertFalse((self.proj / ".novium").exists())

    def test_dry_run_json(self):
        rc, out = _run(["--registry", self.url, "install", "--dry-run", "--json"], self.proj)
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertTrue(data["dryRun"])
        self.assertEqual(data["packages"][0]["name"], "libcore")

    def test_remove_dry_run_keeps_manifest(self):
        before = (self.proj / "novium.json").read_text(encoding="utf-8")
        rc, _ = _run(["--registry", self.url, "remove", "libcore", "--dry-run"], self.proj)
        self.assertEqual(rc, 0)
        after = (self.proj / "novium.json").read_text(encoding="utf-8")
        self.assertEqual(before, after, "dry-run remove must not mutate the manifest")


class TestFrozenOffline(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.proj = self.td / "app"
        self.proj.mkdir()
        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        reg = self.td / "registry.json"
        reg.write_text(json.dumps({
            "registry_version": "1.0",
            "packages": {"libcore": {"0.1.0": {"name": "libcore", "kind": "lang",
                                               "checksum": "abc", "source": ""}}},
        }), encoding="utf-8")
        self.url = reg.as_uri()
        self._old_cache = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cache")

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache
        self._td.cleanup()

    def test_frozen_requires_lockfile(self):
        rc, out = _run(["--registry", self.url, "install", "--frozen"], self.proj)
        self.assertEqual(rc, 1)
        self.assertIn("--frozen", out)

    def test_frozen_reinstalls_from_lock(self):
        rc, _ = _run(["--registry", self.url, "install"], self.proj)
        self.assertEqual(rc, 0)
        self.assertTrue((self.proj / "novium.lock.json").is_file())

        rc, out = _run(["--registry", self.url, "install", "--frozen"], self.proj)
        self.assertEqual(rc, 0)
        self.assertIn("Frozen install", out)

    def test_frozen_detects_manifest_drift(self):
        self.assertEqual(_run(["--registry", self.url, "install"], self.proj)[0], 0)
        m = NoviumManifest.load(self.proj)
        m.dependencies["extra"] = "^1.0.0"
        m.save(self.proj)

        rc, out = _run(["--registry", self.url, "install", "--frozen"], self.proj)
        self.assertEqual(rc, 1)
        self.assertIn("out of date", out)
        self.assertIn("extra", out)

    def test_offline_blocks_uncached_resolution(self):
        # A remote-only package that is not cached, with the registry unreachable
        # offline, must fail rather than silently succeed.
        rc, out = _run(["--registry", self.url, "install", "--offline"], self.proj)
        self.assertEqual(rc, 1)


class TestTransactionalAdd(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.proj = self.td / "app"
        self.proj.mkdir()
        NoviumManifest(name="app", version="0.1.0").save(self.proj)

        reg = self.td / "registry.json"
        reg.write_text(json.dumps({
            "registry_version": "1.0",
            "packages": {"libcore": {"0.1.0": {"name": "libcore", "kind": "lang",
                                               "checksum": "abc", "source": ""}}},
        }), encoding="utf-8")
        self.url = reg.as_uri()
        self._old_cache = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cache")

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache
        self._td.cleanup()

    def test_successful_add_commits_manifest_and_lock(self):
        rc, _ = _run(["--registry", self.url, "add", "libcore@^0.1.0"], self.proj)
        self.assertEqual(rc, 0)
        m = NoviumManifest.load(self.proj)
        self.assertEqual(m.dependencies.get("libcore"), "^0.1.0")
        self.assertTrue((self.proj / "novium.lock.json").is_file())

    def test_failed_add_leaves_manifest_untouched(self):
        before = (self.proj / "novium.json").read_text(encoding="utf-8")
        # No such version exists, so resolution fails before anything is written.
        rc, _ = _run(["--registry", self.url, "add", "libcore@^9.0.0"], self.proj)
        self.assertEqual(rc, 1)
        after = (self.proj / "novium.json").read_text(encoding="utf-8")
        self.assertEqual(before, after, "failed add must not mutate the manifest")
        self.assertFalse((self.proj / "novium.lock.json").exists(),
                         "failed add must not write a lockfile")


class TestIsolatedRun(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.proj = Path(self._td.name) / "app"
        self.proj.mkdir()
        self._old_cache = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(Path(self._td.name) / "cache")

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache
        self._td.cleanup()

    def _write_env(self):
        env_dir = self.proj / ".novium" / "env"
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "env.json").write_text(json.dumps({
            "set": {"NOVIUM_ENV_TAG": "isolated"},
            "prepend": {},
        }), encoding="utf-8")

    def test_isolated_env_helper(self):
        self._write_env()
        env = actions._isolated_env(self.proj, True)
        self.assertIsNotNone(env)
        self.assertEqual(env["NOVIUM_ENV_TAG"], "isolated")
        self.assertIsNone(actions._isolated_env(self.proj, False))

    def test_run_uses_isolated_env(self):
        self._write_env()
        (self.proj / "emit.py").write_text(
            "import os, pathlib\n"
            "pathlib.Path('out.txt').write_text(os.environ.get('NOVIUM_ENV_TAG', 'MISSING'))\n",
            encoding="utf-8")
        m = NoviumManifest(name="app", version="0.1.0")
        m.ecosystem = {"nupm": {"run": f'"{sys.executable}" emit.py'}}
        m.save(self.proj)

        rc = actions.do_run(self.proj, no_sync=True, use_env=True)
        self.assertEqual(rc, 0)
        self.assertEqual((self.proj / "out.txt").read_text(encoding="utf-8"), "isolated")

    def test_run_no_env_flag(self):
        (self.proj / "emit.py").write_text(
            "import os, pathlib\n"
            "pathlib.Path('out.txt').write_text(os.environ.get('NOVIUM_ENV_TAG', 'MISSING'))\n",
            encoding="utf-8")
        m = NoviumManifest(name="app", version="0.1.0")
        m.ecosystem = {"nupm": {"run": f'"{sys.executable}" emit.py'}}
        m.save(self.proj)
        os.environ.pop("NOVIUM_ENV_TAG", None)

        rc = actions.do_run(self.proj, no_sync=True, use_env=False)
        self.assertEqual(rc, 0)
        self.assertEqual((self.proj / "out.txt").read_text(encoding="utf-8"), "MISSING")


class TestVersionSource(unittest.TestCase):
    def test_version_matches_pyproject(self):
        text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
        self.assertIsNotNone(m, "pyproject.toml must declare a version")
        # Packaging metadata uses PEP 440 local form (1.4+l2); CLI displays 1.4-l2.
        self.assertEqual(nupm.__version__, m.group(1).replace("+l", "-l", 1))

    def test_version_flag(self):
        import contextlib as _cl
        from unittest import mock
        buf = io.StringIO()
        tmp = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"NOVIUM_HOME": tmp}):
            with self.assertRaises(SystemExit) as cm, _cl.redirect_stdout(buf):
                main(["--version"])
            self.assertEqual(cm.exception.code, 0)
            self.assertIn(nupm.__version__, buf.getvalue())

    def test_py_typed_marker_present(self):
        self.assertTrue((Path(nupm.__file__).parent / "py.typed").is_file())


class TestWorkspaceSoftwareSelection(unittest.TestCase):
    """`nupm b/r --software <member>` targets a workspace member folder."""

    def setUp(self):
        self._old = os.environ.get("NOVIUM_OFFLINE")
        os.environ["NOVIUM_OFFLINE"] = "1"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("NOVIUM_OFFLINE", None)
        else:
            os.environ["NOVIUM_OFFLINE"] = self._old

    def test_unknown_software_errors_fast(self):
        for cmd in ("b", "r"):
            rc, out = _run([cmd, "--software", "definitely-not-a-member"], REPO)
            self.assertEqual(rc, 1)
            self.assertIn("unknown software", out)

    def test_help_lists_software_flag(self):
        for cmd in ("b", "r"):
            buf = io.StringIO()
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(buf):
                main([cmd, "--help"])
            self.assertEqual(cm.exception.code, 0)
            self.assertIn("--software", buf.getvalue())

    def test_member_resolver_matches_key_and_folder(self):
        from nupm.commands import _resolve_workspace_member

        resolved = _resolve_workspace_member("test-framework")
        if resolved is None:  # workspace not checked out in this environment
            self.skipTest("workspace members not present")
        self.assertEqual(resolved.resolve(),
                         (REPO.parent / "Novium Test framework").resolve())
        # folder-name spelling also resolves
        self.assertEqual(_resolve_workspace_member("Novium Test framework").resolve(),
                         resolved.resolve())
        self.assertIsNone(_resolve_workspace_member("no-such-member"))


class TestSelfLauncher(unittest.TestCase):
    """`nupm` in member-declared commands must resolve back to this NUPM."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-shim-")
        self._old_cache = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = os.path.join(self.tmp, "cache")

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_launcher_argv_points_at_source(self):
        from nupm.smart import _nupm_launcher_argv
        argv = _nupm_launcher_argv()
        self.assertTrue(argv)
        if len(argv) == 2:
            # source checkout: python + entrypoint script that must exist
            self.assertTrue(Path(argv[1]).is_file())

    def test_shim_created_when_nupm_absent_from_path(self):
        import shutil

        from nupm.smart import ensure_nupm_launcher
        if shutil.which("nupm"):
            self.assertEqual(ensure_nupm_launcher(), "")
            return
        bindir = ensure_nupm_launcher()
        self.assertTrue(bindir)
        name = "nupm.cmd" if os.name == "nt" else "nupm"
        shim = Path(bindir) / name
        self.assertTrue(shim.is_file())
        self.assertIn("novium-upm.py", shim.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
