"""Tests for the self-installing Windows EXE payload logic."""
from __future__ import annotations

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
        with mock.patch.object(wi, "remove_from_path") as remove:
            rc = wi.uninstall(install_dir, bin_dir, quiet=True)
        self.assertEqual(rc, 0)
        self.assertFalse(install_dir.exists())
        self.assertFalse(bin_dir.exists())
        remove.assert_called_once_with(bin_dir)

    def test_default_dirs_use_localappdata_or_override(self):
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(self.root)}, clear=False):
            self.assertTrue(wi.default_install_dir().is_absolute())
        with mock.patch.dict("os.environ", {"NOVIUM_INSTALL_DIR": str(self.root / "x")}):
            self.assertEqual(wi.default_install_dir(), self.root / "x")

    def test_main_uninstall_dispatches(self):
        with mock.patch.object(wi, "uninstall", return_value=0) as uninstall:
            rc = wi.main(["--dir", str(self.root / "d"),
                          "--bin-dir", str(self.root / "b"), "--uninstall", "--quiet"])
        self.assertEqual(rc, 0)
        uninstall.assert_called_once()


if __name__ == "__main__":
    unittest.main()
