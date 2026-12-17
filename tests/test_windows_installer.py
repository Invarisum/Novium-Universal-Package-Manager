"""Tests for the self-installing Windows EXE payload logic."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import windows_installer as wi


class TestWindowsInstaller(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bundle = self.root / "bundle"
        (self.bundle / "payload" / "nupm").mkdir(parents=True)
        (self.bundle / "payload" / "nupm" / "__init__.py").write_text(
            "__version__='1.2.0'\n", encoding="utf-8")
        (self.bundle / "payload" / "novium.py").write_text("print('novium')\n",
                                                           encoding="utf-8")
        (self.bundle / "payload" / "novium-upm.py").write_text("print('nupm')\n",
                                                               encoding="utf-8")
        (self.bundle / "bin").mkdir()
        (self.bundle / "bin" / "nupm.exe").write_bytes(b"MZ-nupm")
        (self.bundle / "bin" / "novium.exe").write_bytes(b"MZ-novium")
        self.fallback_dir = self.root / "fallback"
        patcher = mock.patch.object(wi, "fallback_path_dirs",
                                    lambda: [self.fallback_dir])
        patcher2 = mock.patch.object(wi, "register_uninstall_entry",
                                     return_value=True)
        patcher3 = mock.patch.object(wi, "enable_profile_scripts",
                                     return_value=False)
        patcher.start()
        patcher2.start()
        patcher3.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(patcher2.stop)
        self.addCleanup(patcher3.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_install_copies_payload_and_launchers(self):
        install_dir = self.root / "install"
        bin_dir = self.root / "bin"
        result = mock.Mock(returncode=0, stdout="nupm 1.2.0\n")
        with mock.patch.object(wi, "bundle_root", return_value=self.bundle), \
             mock.patch.object(wi, "add_to_path", return_value=True) as add, \
             mock.patch.object(wi.subprocess, "run", return_value=result):
            rc = wi.install(install_dir, bin_dir, True, quiet=True)
        self.assertEqual(rc, 0)
        self.assertTrue((install_dir / "nupm" / "__init__.py").is_file())
        self.assertTrue((bin_dir / "nupm.exe").is_file())
        self.assertTrue((bin_dir / "novium.cmd").is_file())
        add.assert_called_once_with(bin_dir)

    def test_install_refreshes_stale_fallback_launchers_on_path(self):
        # Reproduces the stale ~/.local/bin shims: an older installer dropped
        # 2-byte nupm.exe stubs there, and PowerShell resolves nupm.ps1 before
        # the real nupm.exe on the real bin dir. Re-running the installer must
        # overwrite them even though bin_dir is already on PATH.
        fallback = self.fallback_dir
        fallback.mkdir(parents=True)
        (fallback / "nupm.ps1").write_text("BROKEN", encoding="utf-8")
        (fallback / "nupm.exe").write_bytes(b"BROKEN")
        bin_dir = self.root / "bin"
        result = mock.Mock(returncode=0, stdout="nupm 1.2.0\n")
        with mock.patch.object(wi, "bundle_root", return_value=self.bundle), \
             mock.patch.object(wi, "add_to_path", return_value=False), \
             mock.patch.dict(os.environ,
                             {"PATH": str(bin_dir) + os.pathsep + str(fallback)},
                             clear=False), \
             mock.patch.object(wi.subprocess, "run", return_value=result):
            rc = wi.install(self.root / "install", bin_dir, True, quiet=True)
        self.assertEqual(rc, 0)
        self.assertNotEqual((fallback / "nupm.ps1").read_text(encoding="utf-8"),
                            "BROKEN")
        self.assertEqual((fallback / "nupm.exe").read_bytes(), b"MZ-nupm")

    def test_install_prints_component_style_progress_when_not_quiet(self):
        import contextlib
        import io

        bin_dir = self.root / "bin"
        result = mock.Mock(returncode=0, stdout="nupm 1.2.0\n")
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(wi, "bundle_root", return_value=self.bundle), \
             mock.patch.object(wi, "add_to_path", return_value=True), \
             mock.patch.object(wi.subprocess, "run", return_value=result), \
             contextlib.redirect_stdout(stdout), \
             contextlib.redirect_stderr(stderr):
            rc = wi.install(self.root / "install", bin_dir, True, quiet=False)
        self.assertEqual(rc, 0)
        text = stdout.getvalue() + stderr.getvalue()
        self.assertIn("info: installing NUPM", text)
        self.assertIn("info: host tuple is", text)
        self.assertIn("nupm payload", text)
        self.assertIn("installed", text)
        self.assertIn("launchers", text)
        self.assertIn("verification", text)

    def test_summary_says_ready_now_when_launchers_on_path(self):
        import contextlib
        import io

        # Fallback dir already on PATH: the copy refreshes launchers there,
        # so already-open terminals can run nupm without a restart.
        fallback = self.fallback_dir
        fallback.mkdir(parents=True)
        bin_dir = self.bundle / "bin"  # real launcher payload from setUp
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": str(fallback)},
                             clear=False), \
                contextlib.redirect_stdout(stdout):
            visibility = wi._refresh_launchers(bin_dir, quiet=True)
        self.assertTrue(visibility.ready)
        import contextlib as cl

        buf = io.StringIO()
        with cl.redirect_stdout(buf):
            wi._print_summary(self.root / "install", quiet=False,
                              ready=visibility.ready)
        text = buf.getvalue()
        self.assertIn("ready to run right now", text)
        self.assertNotIn("Close and reopen", text)

    def test_summary_asks_for_restart_only_when_not_visible(self):
        import contextlib
        import io

        with mock.patch.object(wi, "fallback_path_dirs", lambda: []), \
             mock.patch.dict(os.environ, {"PATH": ""}, clear=False):
            visibility = wi._refresh_launchers(self.root / "empty-bin",
                                               quiet=True)
        self.assertFalse(visibility.ready)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            wi._print_summary(self.root / "install", quiet=False,
                              ready=visibility.ready)
        self.assertIn("Close and reopen", buf.getvalue())
        self.assertNotIn("ready to run right now", buf.getvalue())

    def test_prepend_process_path_makes_launcher_resolvable(self):
        bin_dir = self.root / "bin2"
        bin_dir.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(self.root)},
                             clear=False):
            changed = wi._prepend_process_path(bin_dir)
            self.assertTrue(changed)
            self.assertEqual(os.environ["PATH"].split(os.pathsep)[0],
                             str(bin_dir))
            # Second call is a no-op.
            self.assertFalse(wi._prepend_process_path(bin_dir))

    def test_progress_helpers_render_rustup_style_line(self):
        self.assertEqual(wi._human_size(1536), "1.50 KiB")
        self.assertEqual(wi._human_size(20 * 1024 * 1024), "20.00 MiB")

        class FakeStream:
            def __init__(self):
                self.buf = ""

            def write(self, text):
                self.buf += text
                return len(text)

            def flush(self):
                pass

            def isatty(self):
                return True

        import time as _time
        fake = FakeStream()
        started = _time.monotonic() - 2.0
        with mock.patch.object(wi.sys, "stderr", fake):
            wi._progress_line("python", 512 * 1024, 1024 * 1024, started)
            wi._progress_line("python", 1024 * 1024, 1024 * 1024, started, final=True)
        self.assertIn("python", fake.buf)
        self.assertIn("[#####-----]", fake.buf)
        self.assertIn("ETA", fake.buf)
        self.assertTrue(fake.buf.endswith("\n"))

    def test_install_smoke_failure_is_reported(self):
        result = mock.Mock(returncode=1, stdout="")
        with mock.patch.object(wi, "bundle_root", return_value=self.bundle), \
             mock.patch.object(wi, "add_to_path", return_value=False), \
             mock.patch.object(wi.subprocess, "run", return_value=result):
            rc = wi.install(self.root / "i2", self.root / "b2", False, quiet=True)
        self.assertEqual(rc, 1)

    def test_uninstall_removes_tree_and_path(self):
        install_dir = self.root / "install"
        bin_dir = self.root / "bin"
        install_dir.mkdir()
        bin_dir.mkdir()
        with mock.patch.object(wi, "remove_from_path") as remove, \
             mock.patch.object(wi, "remove_uninstall_entry", return_value=True) as uninstall_reg:
            rc = wi.uninstall(install_dir, bin_dir, quiet=True)
        self.assertEqual(rc, 0)
        self.assertFalse(install_dir.exists())
        self.assertFalse(bin_dir.exists())
        remove.assert_called_once_with(bin_dir)
        uninstall_reg.assert_called_once_with(scope="user")

    def test_default_dirs_use_localappdata_or_override(self):
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(self.root)}, clear=False):
            self.assertTrue(wi.default_install_dir().is_absolute())
        with mock.patch.dict("os.environ", {"NOVIUM_INSTALL_DIR": str(self.root / "x")}):
            self.assertEqual(wi.default_install_dir(), self.root / "x")

    @unittest.skipUnless(sys.platform == "win32", "Windows-only test")
    def test_main_uninstall_dispatches(self):
        with mock.patch.object(wi, "uninstall", return_value=0) as uninstall:
            rc = wi.main(["--dir", str(self.root / "d"),
                          "--bin-dir", str(self.root / "b"), "--uninstall", "--quiet"])
        self.assertEqual(rc, 0)
        uninstall.assert_called_once()


if __name__ == "__main__":
    unittest.main()
