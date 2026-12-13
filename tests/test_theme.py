"""Tests for the Claude Code-inspired terminal theme (v1.4)."""
from __future__ import annotations

import io
import os
import unittest
from unittest import mock

from nupm import theme


class TestTheme(unittest.TestCase):
    def setUp(self):
        # pytest captures with a UTF-8 stream; force ASCII glyphs so the
        # fallback assertions are deterministic.
        theme._glyphs = theme._Glyphs(False)

    def test_windows_without_vt_suppresses_ansi(self):
        from nupm import ux

        with (mock.patch.object(ux.sys, "platform", "win32"),
              mock.patch.object(ux, "_windows_vt_ready", return_value=False),
              mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.object(ux.sys.stderr, "isatty", lambda: True)):
            self.assertFalse(ux.color_enabled())
            self.assertEqual(ux.red("boom"), "boom")

    def test_windows_with_vt_allows_ansi(self):
        from nupm import ux

        with (mock.patch.object(ux.sys, "platform", "win32"),
              mock.patch.object(ux, "_windows_vt_ready", return_value=True),
              mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.object(ux.sys.stderr, "isatty", lambda: True)):
            self.assertTrue(ux.color_enabled())
            self.assertIn("\x1b[31m", ux.red("boom"))

    def test_paint_without_color(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            self.assertEqual(theme.paint("x", "red", bold=True), "x")
            self.assertEqual(theme.brand("x"), "x")
            self.assertEqual(theme.dim("x"), "x")
            self.assertEqual(theme.code("x"), "x")

    def test_paint_with_color(self):
        with (mock.patch.dict(os.environ, {"NO_COLOR": ""}, clear=False),
              mock.patch.dict(os.environ)):
            os.environ.pop("NO_COLOR", None)
            os.environ["FORCE_COLOR"] = "1"
            self.assertIn("\x1b[31m", theme.paint("x", "red"))
            self.assertIn("\x1b[1m", theme.paint("x", bold=True))
            self.assertIn("\x1b[2m", theme.dim("x"))
            self.assertIn("\x1b[3m", theme.paint("x", italic=True))
            self.assertIn("\x1b[1;91m", theme.brand())

    def test_unicode_detection_prefers_stream_encoding(self):
        stream = mock.Mock(encoding="cp1252")
        stream.isatty.return_value = False
        with mock.patch.object(theme.sys, "stdout", stream):
            self.assertFalse(theme.unicode_ok())
        stream.encoding = "utf-8"
        with mock.patch.object(theme.sys, "stdout", stream):
            self.assertTrue(theme.unicode_ok())

    def test_unicode_detection_reconfigures_windows_tty(self):
        out = mock.Mock(encoding="cp1252", isatty=lambda: True)
        err = mock.Mock()
        with (mock.patch.object(theme.sys, "stdout", out),
              mock.patch.object(theme.sys, "stderr", err),
              mock.patch.object(theme.sys, "platform", "win32")):
            self.assertTrue(theme.unicode_ok())
        out.reconfigure.assert_called_once_with(encoding="utf-8")
        err.reconfigure.assert_called_once_with(encoding="utf-8")

    def test_unicode_detection_reconfigure_failure_falls_back(self):
        out = mock.Mock(encoding="cp1252", isatty=lambda: True)
        out.reconfigure.side_effect = ValueError("cannot reconfigure")
        with (mock.patch.object(theme.sys, "stdout", out),
              mock.patch.object(theme.sys, "platform", "win32")):
            self.assertFalse(theme.unicode_ok())

    def test_unicode_detection_env_hints_and_platform_fallback(self):
        stream = mock.Mock(encoding="")
        with (mock.patch.object(theme.sys, "stdout", stream),
              mock.patch.dict(os.environ, {"WT_SESSION": "1"}, clear=True)):
            self.assertTrue(theme.unicode_ok())
        with (mock.patch.object(theme.sys, "stdout", stream),
              mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.object(theme.sys, "platform", "linux")):
            self.assertTrue(theme.unicode_ok())
        with (mock.patch.object(theme.sys, "stdout", stream),
              mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.object(theme.sys, "platform", "win32")):
            self.assertFalse(theme.unicode_ok())

    def test_glyph_fallbacks(self):
        ascii_glyphs = theme._Glyphs(False)
        self.assertEqual(ascii_glyphs.star, "*")
        self.assertEqual(ascii_glyphs.check, "v")
        self.assertEqual(ascii_glyphs.tl, "+")
        uni_glyphs = theme._Glyphs(True)
        self.assertEqual(uni_glyphs.star, "✻")
        self.assertEqual(uni_glyphs.check, "✓")

    def test_header_and_status(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            self.assertIn("Section", theme.header("Section"))
            self.assertIn("v", theme.status("ok", "Python", "3.13"))
            self.assertIn("x", theme.status("error", "git"))
            self.assertIn("!", theme.status("warn", "node"))
            self.assertIn("*", theme.status("info", "tip"))
            self.assertIn("-", theme.status("unknown", "other"))

    def test_tree_and_panel(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            rows = theme.tree([("python", "3.13"), ("git", "missing")])
            self.assertEqual(len(rows), 2)
            self.assertIn("python", rows[0])
            panel = theme.panel("Title", ["hello", "world"], width=30)
            self.assertIn("Title", panel)
            self.assertIn("hello", panel)
            self.assertIn("+", panel)
            self.assertIn("|", panel)

    def test_banner_tip_prompt(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            banner = theme.banner("1.4", subtitle="wip")
            self.assertIn("Welcome to NUPM", banner)
            self.assertIn("1.4", banner)
            self.assertIn("wip", banner)
            self.assertNotIn("wip", theme.banner("1.4"))
            self.assertIn("Tip:", theme.tip("run setup"))
            self.assertIn("[y/N]", theme.prompt("Continue?"))
            self.assertIn("[Y/n]", theme.prompt("Continue?", default=True))

    def test_ask_has_no_yesno_suffix(self):
        # Free-form prompts (picker numbers, package names) must not show
        # the [y/N] decoration of yes/no prompts.
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            asked = theme.ask("Pick a number (1-6, q to quit): ")
            self.assertTrue(asked.startswith("?"))
            self.assertIn("Pick a number", asked)
            self.assertNotIn("[y/N]", asked)
            self.assertNotIn("[Y/n]", asked)

    def test_spinner_is_silent_without_tty(self):
        err = io.StringIO()
        with mock.patch.object(theme.sys, "stderr", err):
            spinner = theme.Spinner("working")
            with spinner:
                pass
            spinner.finish("done")
        self.assertEqual(err.getvalue(), "")

    def test_spinner_animates_and_finishes_on_tty(self):
        import time

        from nupm import ux

        class Tty(io.StringIO):
            def isatty(self):
                return True

        err = Tty()
        with (mock.patch.object(theme.sys, "stderr", err),
              mock.patch.object(theme, "enabled", lambda: True),
              mock.patch.object(ux, "flag", lambda name: False),
              theme.Spinner("working", interval=0.01)):
            time.sleep(0.05)
        self.assertIn("\r", err.getvalue())
        self.assertIn("working", err.getvalue())

        err2 = Tty()
        with (mock.patch.object(theme.sys, "stderr", err2),
              mock.patch.object(theme, "enabled", lambda: True),
              mock.patch.object(ux, "flag", lambda name: False)):
            spinner = theme.Spinner("second", interval=0.01)
            with spinner:
                spinner.finish("all done")
        self.assertIn("all done", err2.getvalue())

    def test_panel_ignores_ansi_width(self):
        with (mock.patch.dict(os.environ, {"NO_COLOR": ""}, clear=False),
              mock.patch.dict(os.environ)):
            os.environ.pop("NO_COLOR", None)
            os.environ["FORCE_COLOR"] = "1"
            panel = theme.panel("T", [theme.paint("coloured", "red")], width=24)
            self.assertEqual(len(panel.splitlines()), 3)
            self.assertIn("coloured", panel)


if __name__ == "__main__":
    unittest.main()
