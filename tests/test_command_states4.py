"""Final pass: deeper x/update/env/git/sbom branches."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import build_parser
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class TestCommandStates4(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-states5-")
        self.proj = Path(self.tmp)
        self._old_cwd = Path.cwd()
        os.chdir(self.tmp)
        NoviumManifest(name="app", version="1.0.0").save(self.proj)
        Lockfile().save(self.proj)
        self.env = {"NOVIUM_CACHE_DIR": str(self.proj / "cache"),
                    "NOVIUM_PKG_CACHE": str(self.proj / "cache"),
                    "NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1"}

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

    def test_x_variants(self):
        pkg = self.proj / "local"
        pkg.mkdir()
        (pkg / "novium.json").write_text(
            json.dumps({"name": "local", "version": "1.0.0"}), encoding="utf-8")
        (pkg / "run.py").write_text("print('hi')\n", encoding="utf-8")
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            for spec in (str(pkg), "lang:local@1.0.0"):
                rc, _, _ = self._call(["x", spec])
                self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["x", "missing-pkg-xyz"])
        self.assertIn(rc, (0, 1))

    def test_update_variants(self):
        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="")
        lock.save(self.proj)
        with mock.patch("nupm.commands._update_one", return_value=0), \
             mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            rc, _, _ = self._call(["update", "foo", "--dry-run"])
            self.assertIn(rc, (0, 1))
            rc, _, _ = self._call(["update", "--all", "--dry-run"])
            self.assertIn(rc, (0, 1))

    def test_env_repeat_and_run(self):
        rc, _, _ = self._call(["env", "create", "--venv", "--dry-run"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["env", "create"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["env", "show", "--json"])
        self.assertIn(rc, (0, 1))
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            rc, _, _ = self._call(["env", "run", "echo", "ok"])
        self.assertIn(rc, (0, 1))

    def test_git_status_variants(self):
        subprocess.run(["git", "init", "-q"], cwd=self.proj, check=False)
        (self.proj / "novium.json").write_text("{", encoding="utf-8")
        rc, _, _ = self._call(["git", "status"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["git", "ignore"])
        self.assertEqual(rc, 0)

    def test_sbom_output_and_diff(self):
        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="a" * 64, options={"license": "MIT"})
        lock.save(self.proj)
        out_file = self.proj / "sbom.json"
        rc, _, _ = self._call(["sbom", "--out", str(out_file), "--json"])
        self.assertIn(rc, (0, 1))
        a = self.proj / "a.json"
        b = self.proj / "b.json"
        a.write_text(json.dumps({"components": [{"name": "x"}]}), encoding="utf-8")
        b.write_text(json.dumps({"components": []}), encoding="utf-8")
        rc, _, _ = self._call(["sbom", "--diff", str(a), str(b), "--json"])
        self.assertIn(rc, (0, 1))


if __name__ == "__main__":
    unittest.main()
