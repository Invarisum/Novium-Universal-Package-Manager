"""CLI exit-code contract: 0 success, 1 problem, 2 usage, 130 interrupt."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import build_parser, main


class TestExitCodes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-exit-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _quiet(self, argv, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_success(self):
        rc, out, _ = self._quiet(["joke"], NOVIUM_TROLL="0")
        self.assertEqual(rc, 0)
        self.assertTrue(out.strip())

    def test_missing_manifest_returns_one(self):
        empty = Path(self.tmp) / "empty"
        empty.mkdir()
        rc, _, err = self._quiet(["manifest", "--path", str(empty)])
        self.assertEqual(rc, 1)
        self.assertIn("INVALID", err)

    def test_no_active_runtime_returns_one(self):
        with mock.patch.dict(os.environ, {"NOVIUM_RUNTIMES_DIR": str(Path(self.tmp) / "rt")}):
            rc, _, _ = self._quiet(["runtime", "current"],
                                   NOVIUM_RUNTIMES_DIR=str(Path(self.tmp) / "rt"))
        self.assertEqual(rc, 1)

    def test_unknown_member_returns_one(self):
        rc, _, err = self._quiet(["workspace", "install", "--members", "nope"])
        self.assertEqual(rc, 1)
        self.assertIn("unknown member", err)

    def test_usage_error_returns_two(self):
        with self.assertRaises(SystemExit) as ctx, \
             contextlib.redirect_stderr(io.StringIO()):
            main(["install", "--not-an-option"])
        self.assertEqual(ctx.exception.code, 2)

    def test_interrupt_returns_130(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
             mock.patch("nupm.cli.joke_command", side_effect=KeyboardInterrupt):
            rc = main(["joke"])
        self.assertEqual(rc, 130)
        self.assertIn("interrupted", err.getvalue())

    def test_generic_error_returns_one(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
             mock.patch("nupm.cli.joke_command", side_effect=RuntimeError("boom")):
            rc = main(["joke"])
        self.assertEqual(rc, 1)
        self.assertIn("nupm: error: boom", err.getvalue())

    def test_every_subcommand_help_succeeds(self):
        sub = next(a for a in build_parser()._actions
                   if getattr(a, "dest", None) == "command")
        for name in sub.choices:
            with self.subTest(command=name), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    build_parser().parse_args([name, "--help"])
                self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
