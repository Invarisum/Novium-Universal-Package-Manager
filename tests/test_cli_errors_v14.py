"""v1.4: compact, highlighted CLI errors (no more 90-command white screen)."""
from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from nupm import cli


class TestHighlightedErrors(unittest.TestCase):
    def setUp(self):
        self.err = io.StringIO()

    def _run(self, argv):
        with redirect_stderr(self.err), self.assertRaises(SystemExit) as ctx:
            cli.main(argv)
        self.assertEqual(ctx.exception.code, 2)
        return self.err.getvalue()

    def test_unknown_command_is_compact_and_suggests(self):
        out = self._run(["instl"])
        self.assertIn("unknown command 'instl'", out)
        self.assertIn("Did you mean 'install'?", out)
        self.assertIn("Try: nupm install", out)
        self.assertNotIn("choose from", out)
        self.assertNotIn("usage:", out)

    def test_global_flag_before_typo_still_suggests(self):
        out = self._run(["--quiet", "instl"])
        self.assertIn("unknown command 'instl'", out)
        self.assertIn("Did you mean 'install'?", out)

    def test_subcommand_flag_error_does_not_self_suggest(self):
        out = self._run(["install", "--not-an-option"])
        self.assertIn("unrecognized option '--not-an-option'", out)
        self.assertNotIn("unknown command 'install'", out)

    def test_invalid_choice_lists_valid_values(self):
        out = self._run(["init", "--kind", "bogus"])
        self.assertIn("invalid value 'bogus' for --kind", out)
        self.assertIn("Valid values:", out)

    def test_missing_argument_is_pointed_at(self):
        out = self._run(["add"])
        self.assertIn("missing required argument 'package'", out)

    def test_bad_type_is_pointed_at(self):
        out = self._run(["add", "x", "--jobs", "abc"])
        self.assertIn("invalid value 'abc' for --jobs", out)

    def test_force_color_highlights_token(self):
        with (mock.patch.dict("os.environ", {"FORCE_COLOR": "1"}, clear=False),
              mock.patch.dict("os.environ")):
            os.environ.pop("NO_COLOR", None)
            out = self._run(["instl"])
        self.assertIn("\x1b[31m", out)
        self.assertIn("\x1b[1m", out)

    def test_no_color_keeps_plain_text(self):
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}, clear=False):
            out = self._run(["instl"])
        self.assertNotIn("\x1b[", out)
        self.assertIn("unknown command 'instl'", out)

    def test_interactive_correction_runs_fixed_command(self):
        out = io.StringIO()
        with (redirect_stderr(self.err), redirect_stdout(out),
              mock.patch.object(cli, "_interactive", return_value=True),
              mock.patch.object(cli.sys, "stdin") as stdin):
            stdin.readline.return_value = "\n"  # Enter = accept
            rc = cli.main(["jok"])
        self.assertEqual(rc, 0)
        self.assertIn("Run 'nupm joke' instead?", self.err.getvalue())
        self.assertTrue(out.getvalue().strip())

    def test_declining_correction_keeps_exit_two(self):
        with (mock.patch.dict("os.environ", {"NOVIUM_TROLL": "1"}, clear=False),
              mock.patch.object(cli, "_interactive", return_value=True),
              mock.patch.object(cli.sys, "stdin") as stdin,
              redirect_stderr(self.err)):
            stdin.readline.return_value = "n\n"
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["instl"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("(", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()
