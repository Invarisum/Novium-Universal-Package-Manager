"""Tests for the calm UX layer, progressive help and discovery commands."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import cli, ux


class TestUXHelpers(unittest.TestCase):
    def test_session_scopes_flags_and_resets(self):
        ns = mock.Mock(quiet=True, global_json=True, global_yes=True,
                       non_interactive=True, verbose=False, explain=False)
        with ux.session(ns):
            self.assertTrue(ux.flag("quiet"))
            self.assertTrue(ux.flag("json"))
            with ux.session(mock.Mock(quiet=False, global_json=False,
                                      global_yes=False, non_interactive=False,
                                      verbose=False, explain=False)):
                self.assertTrue(ux.flag("quiet"))  # nested inherits
        self.assertFalse(ux.flag("quiet"))
        self.assertFalse(ux.flag("json"))

    def test_output_helpers_respect_quiet_and_verbose(self):
        ns = mock.Mock(quiet=False, global_json=False, global_yes=False,
                       non_interactive=False, verbose=False, explain=False)
        out, err = io.StringIO(), io.StringIO()
        with ux.session(ns), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ux.note("hello")
            ux.hint("nupm doctor")
            ux.detail("hidden")
            ux.warn("careful")
        self.assertIn("hello", out.getvalue())
        self.assertIn("Try: nupm doctor", out.getvalue())
        self.assertNotIn("hidden", out.getvalue())
        self.assertIn("heads up", err.getvalue())

    def test_explain_alone_shows_detail(self):
        ns = mock.Mock(quiet=False, global_json=False, global_yes=False,
                       non_interactive=False, verbose=False, explain=True)
        out = io.StringIO()
        with ux.session(ns), contextlib.redirect_stdout(out):
            ux.detail("context")
        self.assertIn("context", out.getvalue())

    def test_confirm_modes(self):
        yes = mock.Mock(quiet=False, global_json=False, global_yes=True,
                        non_interactive=True, verbose=False, explain=False)
        with ux.session(yes):
            self.assertTrue(ux.confirm("Apply?"))
        no = mock.Mock(quiet=True, global_json=False, global_yes=False,
                       non_interactive=True, verbose=False, explain=False)
        with ux.session(no):
            self.assertFalse(ux.confirm("Apply?"))
        tty = mock.Mock(quiet=False, global_json=False, global_yes=False,
                        non_interactive=False, verbose=False, explain=False)
        with mock.patch("nupm.ux.sys.stdin.isatty", return_value=True), \
             ux.session(tty), mock.patch("builtins.input", return_value="y"):
            self.assertTrue(ux.confirm("Apply?"))
        with ux.session(tty), mock.patch("builtins.input", side_effect=EOFError), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ux.confirm("Apply?"))


class TestColorAndVT(unittest.TestCase):
    def setUp(self):
        self._vt = ux._vt_ready
        ux._vt_ready = None

    def tearDown(self):
        ux._vt_ready = self._vt

    def test_non_windows_short_circuit(self):
        with mock.patch.object(ux.sys, "platform", "linux"):
            self.assertTrue(ux._windows_vt_ready())

    def test_cached_result_used_when_not_enabling(self):
        ux._vt_ready = True
        with mock.patch.object(ux.sys, "platform", "win32"):
            self.assertTrue(ux._windows_vt_ready())

    def _fake_ctypes(self, kernel32):
        from types import SimpleNamespace

        return SimpleNamespace(
            windll=SimpleNamespace(kernel32=kernel32),
            c_uint32=lambda: SimpleNamespace(value=0),
            byref=lambda obj: obj,
        )

    def test_console_mode_enables_vt_when_ready(self):
        class Kernel32:
            mode = 0

            def GetStdHandle(self, handle):
                return handle

            def GetConsoleMode(self, handle, ref):
                ref.value = self.mode
                return True

            def SetConsoleMode(self, handle, value):
                self.mode = value
                return True

        fake = self._fake_ctypes(Kernel32())
        with (mock.patch.object(ux.sys, "platform", "win32"),
              mock.patch.dict(ux.sys.modules, {"ctypes": fake})):
            self.assertTrue(ux._windows_vt_ready(enable=True))
        self.assertTrue(ux._vt_ready)

    def test_console_mode_failure_returns_false(self):
        class Kernel32:
            def GetStdHandle(self, handle):
                return handle

            def GetConsoleMode(self, handle, ref):
                return False

        fake = self._fake_ctypes(Kernel32())
        with (mock.patch.object(ux.sys, "platform", "win32"),
              mock.patch.dict(ux.sys.modules, {"ctypes": fake})):
            self.assertFalse(ux._windows_vt_ready(enable=False))
        self.assertFalse(ux._vt_ready)

    def test_ctypes_exception_is_swallowed(self):
        class Kernel32:
            def GetStdHandle(self, handle):
                raise RuntimeError("no console")

        fake = self._fake_ctypes(Kernel32())
        with (mock.patch.object(ux.sys, "platform", "win32"),
              mock.patch.dict(ux.sys.modules, {"ctypes": fake})):
            self.assertFalse(ux._windows_vt_ready())

    def test_color_enabled_respects_json_and_dumb_terminal(self):
        ns = mock.Mock(quiet=False, global_json=True, global_yes=False,
                       non_interactive=False, verbose=False, explain=False)
        with ux.session(ns):
            self.assertFalse(ux.color_enabled())

        with mock.patch.object(ux.sys, "argv", ["nupm", "--json"]), \
             mock.patch.object(ux, "in_session", lambda: False):
            self.assertFalse(ux.color_enabled())

        with mock.patch.dict("os.environ", {"TERM": "dumb"}, clear=True):
            self.assertFalse(ux.color_enabled())

    def test_color_helper_wrappers(self):
        for helper in (ux.green, ux.bold, ux.red, ux.yellow, ux.cyan):
            self.assertEqual(helper("plain"), "plain")


class TestProgressAndTiming(unittest.TestCase):
    def test_formatters(self):
        self.assertEqual(ux.human_bytes(512), "512B")
        self.assertEqual(ux.human_bytes(2048), "2.0KB")
        self.assertEqual(ux.duration(1.25), "1.2s")
        self.assertIn("m ", ux.duration(75))

    def test_progress_eta_and_tiny_suppression(self):
        err = io.StringIO()
        big = ux.Progress("bigpkg", min_bytes=1 << 20)
        with contextlib.redirect_stderr(err):
            big(512, 2 << 20)
            big(512, 2 << 20)
            big.finish()
        text = err.getvalue()
        self.assertIn("%", text)
        self.assertIn("left", text)
        self.assertIn("bigpkg:", text)

        err = io.StringIO()
        tiny = ux.Progress("tinypkg")
        with contextlib.redirect_stderr(err):
            tiny(50, 50)
            tiny.finish()
        self.assertEqual(err.getvalue(), "")

    def test_progress_finish_pads_to_fixed_width(self):
        # Regression: the final line must cover the whole joke-bearing
        # progress line, not just trail a few spaces after it.
        err = io.StringIO()
        prog = ux.Progress("bigpkg", min_bytes=1 << 20)
        with contextlib.redirect_stderr(err):
            prog(512, 2 << 20)
            prog.finish()
        final = err.getvalue().split("\r")[-1].rstrip("\n")
        self.assertEqual(len(final), 139)
        self.assertTrue(final.strip().startswith("bigpkg:"))


class TestProgressiveHelp(unittest.TestCase):
    def test_default_help_lists_every_command(self):
        """Contract: `nupm --help` enumerates the full CLI surface."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.build_parser().print_help()
        text = out.getvalue()
        self.assertIn("init", text)
        self.assertIn("self-update", text)
        self.assertIn("harden", text)
        self.assertIn("restore", text)

    def test_help_all_shows_everything(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.build_parser(show_all=True).print_help()
        self.assertIn("Update nupm itself from registry", out.getvalue())

    def test_help_all_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["help", "all"])
        self.assertEqual(rc, 0)
        self.assertIn("self-update", out.getvalue())


class TestDiscoveryCommands(unittest.TestCase):
    def test_quickstart_without_manifest_hints(self):
        with tempfile.TemporaryDirectory() as td:
            err = io.StringIO()
            with contextlib.redirect_stdout(err):
                rc = cli.main(["quickstart", "--path", td])
            self.assertEqual(rc, 1)
            self.assertIn("nupm init", err.getvalue())

    def test_quickstart_with_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "novium.json").write_text(
                json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["quickstart", "--path", td])
            self.assertEqual(rc, 0)
            self.assertIn("demo", out.getvalue())

    def test_explain_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["explain", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertIn("audit", data)
        self.assertIn("policy", data)
        self.assertIn("recommendations", data)

    def test_global_json_reaches_subcommand(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["--json", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("packages", json.loads(out.getvalue()))

    def test_error_hint_is_printed(self):
        with tempfile.TemporaryDirectory() as td:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli.main(["manifest", "--path", td])
            self.assertEqual(rc, 1)
            self.assertIn("Try:", out.getvalue() + err.getvalue())

    def test_quiet_suppresses_hint(self):
        with tempfile.TemporaryDirectory() as td:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = cli.main(["--quiet", "manifest", "--path", td])
            self.assertEqual(rc, 1)
            self.assertNotIn("Try:", err.getvalue())

    def test_self_update_check_flag(self):
        with mock.patch("nupm.selfupdate.check_self_update",
                        return_value=(True, "1.0.0", "2.0.0")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["self-update", "--check"])
        self.assertEqual(rc, 0)
        self.assertIn("2.0.0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
