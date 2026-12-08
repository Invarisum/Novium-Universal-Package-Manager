"""Tests for the pure ``novium`` runner/builder and the ``nupm novium`` subcommand."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import cli, runner


def _make_stack(tmp: str) -> Path:
    root = Path(tmp)
    member = root / "tiny"
    member.mkdir()
    (member / "novium.json").write_text(
        json.dumps({"name": "tiny", "version": "9.9.9", "kind": "lang"}),
        encoding="utf-8",
    )
    (root / "novium.workspace.json").write_text(
        json.dumps({
            "workspace": "novium-stack",
            "version": "1.0.0",
            "members": {"tiny": {"path": "tiny", "version": "9.9.9"}},
        }),
        encoding="utf-8",
    )
    return root


class TestPureRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = _make_stack(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _dry(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = runner.main(["--stack", str(self.root), "--dry-run", *args])
        return rc, out.getvalue()

    def test_only_dev_loop_actions_are_exposed(self):
        self.assertEqual(set(runner.RUNNER_ACTIONS),
                         {"build", "b", "run", "r", "test", "t", "lint"})
        self.assertNotIn("install", runner.RUNNER_ACTIONS)
        self.assertNotIn("runtime", runner.RUNNER_ACTIONS)
        self.assertNotIn("list", runner.RUNNER_ACTIONS)

    def test_build_member_dry_run(self):
        rc, out = self._dry("build", "tiny")
        self.assertEqual(rc, 0)
        self.assertIn("nupm b", out)
        self.assertIn(str((self.root / "tiny").resolve()), out)

    def test_build_current_project_dry_run(self):
        rc, out = self._dry("build")
        self.assertEqual(rc, 0)
        self.assertIn("nupm b", out)

    def test_member_and_action_orders_match(self):
        rc_a, out_a = self._dry("b", "tiny")
        rc_b, out_b = self._dry("tiny", "b")
        self.assertEqual(rc_a, 0)
        self.assertEqual(rc_b, 0)
        self.assertEqual(out_a, out_b)

    def test_run_extras_are_forwarded(self):
        rc, out = self._dry("run", "tiny", "--", "--flag")
        self.assertEqual(rc, 0)
        self.assertIn("nupm r -- --flag", out)

    def test_family_actions_are_not_available_standalone(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = runner.main(["--stack", str(self.root), "--dry-run", "i", "tiny"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown action or member 'i'", err.getvalue())


class TestRunnerDispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = _make_stack(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_help_with_no_args(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = runner.main([])
        self.assertEqual(rc, 0)
        self.assertIn("usage: novium", out.getvalue())

    def test_dry_run_flag_after_action(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = runner.main(["--stack", str(self.root), "build", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("nupm b", out.getvalue())

    def test_member_without_action_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = runner.main(["--stack", str(self.root), "tiny"])
        self.assertEqual(rc, 2)
        self.assertIn("needs a build/run/test/lint action", err.getvalue())

    def test_real_dispatch_runs_nupm_main(self):
        with mock.patch("nupm.cli.main", return_value=0) as nupm_main, \
             contextlib.redirect_stdout(io.StringIO()):
            rc = runner.main(["--stack", str(self.root), "build"])
        self.assertEqual(rc, 0)
        nupm_main.assert_called_once_with(["b"])

    def test_real_dispatch_chdirs_to_member(self):
        seen = []
        with mock.patch("nupm.cli.main",
                        side_effect=lambda argv: seen.append(Path.cwd()) or 0), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = runner.main(["--stack", str(self.root), "build", "tiny"])
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [(self.root / "tiny").resolve()])

    def test_dispatch_normalizes_system_exit(self):
        with mock.patch("nupm.cli.main", side_effect=SystemExit(3)), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = runner.main(["--stack", str(self.root), "build"])
        self.assertEqual(rc, 3)


class TestNoviumSubcommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = _make_stack(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_forwards_everything_to_family_cli(self):
        with mock.patch("nupm.family.main", return_value=0) as family_main:
            rc = cli.main(["novium", "--stack", str(self.root), "--dry-run",
                           "i", "tiny"])
        self.assertEqual(rc, 0)
        family_main.assert_called_once_with(
            ["--dry-run", "--stack", str(self.root), "i", "tiny"]
        )

    def test_list_works_through_nupm(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["novium", "--stack", str(self.root), "list"])
        self.assertEqual(rc, 0)
        self.assertIn("tiny", out.getvalue())


if __name__ == "__main__":
    unittest.main()
