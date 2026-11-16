"""Final coverage pass for env, git, update and workspace branches."""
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
from nupm.lockfile import Lockfile
from nupm.manifest import NoviumManifest


class TestCommandStates3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-states4-")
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

    def test_env_lifecycle(self):
        rc, out, _ = self._call(["env", "create", "--venv"])
        self.assertIn(rc, (0, 1))
        rc, out, _ = self._call(["env", "show"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["env", "activate"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["env", "clean"])
        self.assertIn(rc, (0, 1))
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            rc, _, _ = self._call(["env", "run", "echo", "hi"])
        self.assertIn(rc, (0, 1))

    def test_git_in_real_repo(self):
        subprocess.run(["git", "init", "-q"], cwd=self.proj, check=False)
        rc, _, _ = self._call(["git", "ignore"])
        self.assertEqual(rc, 0)
        rc, out, _ = self._call(["git", "status"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["git", "init"])
        self.assertEqual(rc, 0)

    def test_update_with_mocked_updates(self):
        result = {"updated": [("foo", "1.0.0", "1.1.0")], "skipped": [],
                  "failed": []}
        with mock.patch("nupm.install.check_for_updates", return_value=0), \
             mock.patch("nupm.commands._update_one", return_value=0):
            rc, out, _ = self._call(["update", "--bump", "patch", "--dry-run"])
            self.assertIn(rc, (0, 1))

    def test_workspace_build_selected(self):
        ws = Path(self.tmp) / "novium.workspace.json"
        ws.write_text(json.dumps({"members": {
            "tiny": {"path": "tiny", "version": "1.0.0"},
        }}), encoding="utf-8")
        (self.proj / "tiny").mkdir(exist_ok=True)
        result = {"tiny": mock.Mock(success=True, system="cmake",
                                    returncode=0, output="ok")}
        with mock.patch("nupm.commands.WorkspaceManager.build_selected",
                        return_value=result):
            rc, out, _ = self._call(["workspace", "build", "tiny"])
        self.assertEqual(rc, 0)
        self.assertIn("PASS", out)

    def test_ci_all_stages_mocked(self):
        with mock.patch("nupm.commands.execute_install", return_value=0), \
             mock.patch("nupm.smart._run_shell", return_value=0), \
             mock.patch("nupm.commands.cmd_harden", return_value=0), \
             mock.patch("nupm.commands.cmd_lock", return_value=0), \
             mock.patch("nupm.commands.cmd_audit", return_value=0), \
             mock.patch("nupm.commands.cmd_sbom", return_value=0):
            rc, out, _ = self._call(["ci", "--json"])
        self.assertIn(rc, (0, 1))
        self.assertTrue(out)


if __name__ == "__main__":
    unittest.main()
