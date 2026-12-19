"""Troll mode and the joke command."""
from __future__ import annotations

import contextlib
import io
import os
import unittest
from unittest import mock

from nupm import troll


class TestTroll(unittest.TestCase):
    def test_joke_command_prints_a_joke(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = troll.joke_command()
        self.assertEqual(rc, 0)
        self.assertIn(out.getvalue().strip(), troll._TROLL_JOKES)

    def test_2038_joke_is_in_the_pool(self):
        self.assertIn(
            "Somewhere in 1973 a developer doing 32-bit integer looked at "
            "2038 and said \"that's future me's problem.\" "
            "Most relatable line of code ever written.",
            troll._TROLL_JOKES)

    def test_unique_jokes_never_repeat_and_cap_at_pool(self):
        dealt = troll.unique_jokes(10)
        self.assertEqual(len(dealt), 10)
        self.assertEqual(len(set(dealt)), 10)
        self.assertTrue(all(j in troll._TROLL_JOKES for j in dealt))
        capped = troll.unique_jokes(999999)
        self.assertEqual(len(capped), len(troll._TROLL_JOKES))
        self.assertEqual(set(capped), set(troll._TROLL_JOKES))

    def test_unique_jokes_deals_queued_joke_first(self):
        with mock.patch("nupm.videomode.joke_index", return_value=7):
            dealt = troll.unique_jokes(5)
        self.assertEqual(dealt[0], troll._TROLL_JOKES[7])
        self.assertEqual(len(set(dealt)), 5)

    def test_joke_pool_is_varied(self):
        self.assertGreaterEqual(len(troll._TROLL_JOKES), 25)
        self.assertTrue(all(isinstance(j, str) and j for j in troll._TROLL_JOKES))
        self.assertEqual(len(set(troll._TROLL_JOKES)), len(troll._TROLL_JOKES))

    def test_troll_mode_opt_in(self):
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}):
            self.assertTrue(troll.troll_enabled())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(troll.troll_enabled())

    def test_trollify_appends_a_joke_only_when_enabled(self):
        message = "package not found"
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "yes"}):
            decorated = troll.trollify(message)
        self.assertTrue(decorated.startswith(message))
        # Strip only the wrapper parens; some jokes themselves end with ".)",
        # so strip("() ") would corrupt them and make this test flaky.
        line = decorated.split("\n", 1)[1].strip()
        self.assertIn(line[1:-1], troll._TROLL_JOKES)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(troll.trollify(message), message)

    def test_manifest_error_is_trollified(self):
        import tempfile

        from nupm.cli import main
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}), \
             contextlib.redirect_stderr(err):
            rc = main(["manifest", "--path", td])
        self.assertEqual(rc, 1)
        self.assertIn("\n  (", err.getvalue())

    def test_cli_error_is_trollified(self):
        from nupm.cli import main
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}), \
             contextlib.redirect_stderr(err), \
             mock.patch("nupm.cli.joke_command", side_effect=RuntimeError("boom")):
            rc = main(["joke"])
        self.assertEqual(rc, 1)
        self.assertIn("boom", err.getvalue())
        self.assertIn("\n  (", err.getvalue())

    def test_typo_joke_uses_both_words(self):
        for _ in range(20):
            joke = troll.typo_joke("instl", "install")
            self.assertIn("instl", joke)
            self.assertIn("install", joke)

    def test_active_opt_out_and_non_tty(self):
        # Pin BOTH std streams to non-TTY fakes so the outcome cannot depend
        # on whether the outer runner captured them (pytest) or a real
        # console is attached (plain `python -m unittest`).
        fake_in, fake_out, fake_err = io.StringIO(), io.StringIO(), io.StringIO()
        for fake in (fake_in, fake_out, fake_err):
            mock.patch.object(fake, "isatty", return_value=False).start()
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "0"}):
            self.assertFalse(troll.active())
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch("sys.stdin", fake_in), \
                mock.patch("sys.stderr", fake_err), \
                mock.patch("nupm.ux.flag", return_value=False):
            self.assertFalse(troll.active())
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}):
            self.assertTrue(troll.active())

    def test_line_only_when_active(self):
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "0"}):
            self.assertEqual(troll.line("a joke"), "")
        with mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}):
            self.assertIn("a joke", troll.line("a joke"))

    def test_cli_typo_gets_typo_joke(self):
        from nupm.cli import main
        err = io.StringIO()
        with (mock.patch.dict(os.environ, {"NOVIUM_TROLL": "1"}),
              contextlib.redirect_stderr(err),
              self.assertRaises(SystemExit)):
            main(["instl"])
        text = err.getvalue()
        self.assertIn("Did you mean 'install'?", text)
        self.assertIn("instl", text.split("(")[-1])


if __name__ == "__main__":
    unittest.main()
