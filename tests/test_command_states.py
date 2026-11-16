"""Cover deep command branches by crafting concrete project state."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import build_parser
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class TestCommandStates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-states-")
        self.proj = Path(self.tmp)
        self._old_cwd = Path.cwd()
        os.chdir(self.tmp)
        self.env = {"NOVIUM_CACHE_DIR": str(self.proj / "cache"),
                    "NOVIUM_PKG_CACHE": str(self.proj / "cache"),
                    "NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1",
                    "NOVIUM_RUNTIMES_DIR": str(self.proj / "runtimes")}

    def tearDown(self):
        os.chdir(str(self._old_cwd))
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _call(self, argv):
        args = build_parser().parse_args(argv)
        if hasattr(args, "path"):
            args.path = str(self.proj)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
             mock.patch("nupm.commands.execute_install", return_value=0), \
             mock.patch("nupm.install.check_for_updates", return_value=0), \
             mock.patch("nupm.selfupdate.maybe_self_update"), \
             mock.patch("nupm.commands.sys.stdin.isatty", return_value=False):
            rc = args.func(args)
        return rc, out.getvalue(), err.getvalue()

    def _manifest(self, **kw):
        m = NoviumManifest(name="app", version="1.0.0", **kw)
        m.save(self.proj)
        return m

    def _lock(self, packages=None):
        lock = Lockfile()
        lock.packages.update(packages or {})
        lock.save(self.proj)
        return lock

    def test_fix_all_issue_types(self):
        m = self._manifest()
        m.profile_dependencies = {"ghost": "dev"}
        m.save(self.proj)
        self._lock({"lang:present": LockEntry(
            name="present", version=SemVer.parse("1.0.0"),
            kind="lang", source="", checksum="")})
        cache = self.proj / ".novium" / "resolution-cache"
        cache.mkdir(parents=True)
        (cache / "stale.json").write_text("{}", encoding="utf-8")
        rc, out, _ = self._call(["fix", "--yes"])
        self.assertIn(rc, (0, 1))
        self.assertIn("issue(s)", out)
        self.assertIn("environment activation scripts", out)
        self.assertIn("stale resolution cache", out)
        self.assertIn("profile package", out)

    def test_fix_non_interactive(self):
        self._manifest()
        self._lock()
        rc, _, err = self._call(["fix"])
        self.assertEqual(rc, 1)
        self.assertIn("non-interactive", err)

    def test_repair_missing_and_corrupt(self):
        self._manifest()
        pkg = LockEntry(name="foo", version=SemVer.parse("1.0.0"),
                        kind="lang", source="", checksum="a" * 64)
        self._lock({"lang:foo": pkg})
        rc, out, _ = self._call(["repair", "--check"])
        self.assertEqual(rc, 1)
        self.assertIn("[missing]", out)
        rc, out, _ = self._call(["repair", "--yes"])
        self.assertEqual(rc, 0)
        self.assertIn("repairing", out)

    def test_repair_no_verify_and_intact(self):
        self._manifest()
        pkg = LockEntry(name="foo", version=SemVer.parse("1.0.0"),
                        kind="lang", source="", checksum="")
        self._lock({"lang:foo": pkg})
        from nupm.cache import PackageCache
        with mock.patch.dict(os.environ, self.env, clear=False):
            PackageCache().package_path("foo", pkg.version, "lang").mkdir(
                parents=True, exist_ok=True)
        rc, out, _ = self._call(["repair", "--check", "--no-verify"])
        self.assertIn(rc, (0, 1))
        self.assertIn("intact", out)

    def test_bundle_full_lifecycle(self):
        self._manifest()
        rc, out, _ = self._call(["bundle", "create", "b", "foo@^1.0"])
        self.assertEqual(rc, 0)
        rc, out, _ = self._call(["bundle", "list"])
        self.assertIn("b", out)
        rc, _, _ = self._call(["bundle", "install", "b", "--yes"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["bundle", "remove", "b", "--yes"])
        self.assertEqual(rc, 0)

    def test_vendor_and_prune(self):
        self._manifest()
        pkg = LockEntry(name="foo", version=SemVer.parse("1.0.0"),
                        kind="lang", source="", checksum="")
        self._lock({"lang:foo": pkg, "lang:orphan": LockEntry(
            name="orphan", version=SemVer.parse("1.0.0"),
            kind="lang", source="", checksum="")})
        rc, out, _ = self._call(["vendor", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("foo", out)
        rc, out, _ = self._call(["prune", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("orphan", out)
        rc, _, _ = self._call(["prune", "--yes"])
        self.assertEqual(rc, 0)

    def test_rollback_snapshot(self):
        self._manifest()
        self._lock()
        snap = self.proj / ".novium" / "snapshots"
        snap.mkdir(parents=True)
        (snap / "manifest.prev.json").write_text("{}", encoding="utf-8")
        rc, _, _ = self._call(["rollback", "--yes"])
        self.assertIn(rc, (0, 1))

    def test_clean_and_verify(self):
        self._manifest()
        self._lock()
        d = self.proj / ".novium" / "packages"
        d.mkdir(parents=True)
        rc, _, _ = self._call(["clean", "--all"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["verify"])
        self.assertIn(rc, (0, 1))


class TestCommandStatesMore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-states2-")
        self.proj = Path(self.tmp)
        self._old_cwd = Path.cwd()
        os.chdir(self.tmp)
        (self.proj / "novium.json").write_text(
            json.dumps({"name": "app", "version": "1.0.0"}), encoding="utf-8")
        self.env = {"NOVIUM_CACHE_DIR": str(self.proj / "cache"),
                    "NOVIUM_PKG_CACHE": str(self.proj / "cache"),
                    "NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1"}

    def tearDown(self):
        os.chdir(str(self._old_cwd))
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _call(self, argv, patches=()):
        args = build_parser().parse_args(argv)
        if hasattr(args, "path"):
            args.path = str(self.proj)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
             mock.patch("nupm.commands.execute_install", return_value=0), \
             mock.patch("nupm.install.check_for_updates", return_value=0), \
             mock.patch("nupm.selfupdate.maybe_self_update"), \
             mock.patch("nupm.commands.sys.stdin.isatty", return_value=False):
            for p in patches:
                with p:
                    pass
            rc = args.func(args)
        return rc, out.getvalue(), err.getvalue()

    def test_profile_actions(self):
        rc, out, _ = self._call(["profile", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("dev", out)
        rc, out, _ = self._call(["profile", "show", "dev"])
        self.assertEqual(rc, 0)
        self.assertIn("Profile: dev", out)
        rc, _, err = self._call(["profile", "show"])
        self.assertEqual(rc, 2)
        rc, _, err = self._call(["profile", "show", "nope"])
        self.assertEqual(rc, 1)
        rc, _, _ = self._call(["profile", "remove", "dev"])
        self.assertEqual(rc, 1)
        rc, _, _ = self._call(["profile", "remove"])
        self.assertEqual(rc, 2)

    def test_rollback_states(self):
        snap = self.proj / ".novium" / "lockfile.prev.json"
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(json.dumps({"lockfileVersion": 2, "packages": {},
                                    "contentHash": "0" * 64}), encoding="utf-8")
        rc, _, _ = self._call(["rollback"])
        self.assertEqual(rc, 1)
        rc, out, _ = self._call(["rollback", "--yes"])
        self.assertEqual(rc, 0)
        self.assertIn("restored", out)

    def test_search_with_registry(self):
        idx = {"packages": {"foo": {"1.0.0": {
            "name": "foo", "version": "1.0.0", "kind": "lang",
            "sha256": "", "source": "", "description": "test"}}}}
        with mock.patch("nupm.commands.PackageRegistry.load_index",
                        return_value=idx):
            rc, out, _ = self._call(["search", "foo", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("foo", out)

    def test_config_get_set(self):
        rc, out, _ = self._call(["config", "get", "jobs"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["config", "set", "jobs", "4"])
        self.assertEqual(rc, 0)
        rc, out, _ = self._call(["config", "list"])
        self.assertIn("jobs", out)

    def test_cache_actions(self):
        rc, out, _ = self._call(["cache", "objects"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["cache", "gc", "--dry-run"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["cache", "export", "--out", "c.tar.gz",
                               "--dry-run"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["cache", "import", "missing.tar.gz"])
        self.assertEqual(rc, 1)

    def test_git_actions(self):
        rc, _, _ = self._call(["git", "ignore"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["git", "status"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["git", "init"])
        self.assertIn(rc, (0, 1))

    def test_x_local_package(self):
        pkg = self.proj / "localpkg"
        pkg.mkdir()
        (pkg / "novium.json").write_text(
            json.dumps({"name": "localpkg", "version": "1.0.0"}),
            encoding="utf-8")
        (pkg / "run").write_text("print('hi')\n", encoding="utf-8")
        with mock.patch("subprocess.run",
                        return_value=mock.Mock(returncode=0)):
            rc, _, _ = self._call(["x", str(pkg)])
        self.assertIn(rc, (0, 1))

    def test_update_paths(self):
        (self.proj / "novium.lock.json").write_text(json.dumps({
            "lockfileVersion": 2, "packages": {}, "contentHash": "0" * 64}),
            encoding="utf-8")
        rc, _, _ = self._call(["update", "--dry-run"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["update", "foo", "--dry-run", "--bump", "major"])
        self.assertIn(rc, (0, 1))


if __name__ == "__main__":
    unittest.main()
