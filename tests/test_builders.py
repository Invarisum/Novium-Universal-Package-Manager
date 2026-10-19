"""Tests for the build-tool detection and dispatch layer (``nupm.builders``)."""
import sys
import tempfile
import unittest
from pathlib import Path

from nupm.builders import ProjectBuilder


class TestDetectBuildSystem(unittest.TestCase):
    def _detect(self, marker: str) -> str:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            if marker:
                (d / marker).write_text("", encoding="utf-8")
            return ProjectBuilder.detect_build_system(d)

    def test_cmake(self):
        self.assertEqual(self._detect("CMakeLists.txt"), "cmake")

    def test_cargo(self):
        self.assertEqual(self._detect("Cargo.toml"), "cargo")

    def test_go(self):
        self.assertEqual(self._detect("go.mod"), "go")

    def test_python_pyproject(self):
        self.assertEqual(self._detect("pyproject.toml"), "python")

    def test_python_setup_py(self):
        self.assertEqual(self._detect("setup.py"), "python")

    def test_generic(self):
        self.assertEqual(self._detect(""), "generic")


class TestRunCmd(unittest.TestCase):
    def test_success_captures_stdout(self):
        rc, out = ProjectBuilder._run_cmd(
            [sys.executable, "-c", "print('BUILD_OK')"], Path.cwd())
        self.assertEqual(rc, 0)
        self.assertIn("BUILD_OK", out)

    def test_missing_binary_returns_error(self):
        rc, out = ProjectBuilder._run_cmd(
            ["definitely-not-a-real-tool-xyz"], Path.cwd())
        self.assertEqual(rc, -1)
        self.assertTrue(out)


class TestBuildDispatch(unittest.TestCase):
    def test_generic_success(self):
        with tempfile.TemporaryDirectory() as td:
            res = ProjectBuilder.build(Path(td))
            self.assertTrue(res.success)
            self.assertEqual(res.system, "none")

    def test_cmake_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.10)\n", encoding="utf-8")
            res = ProjectBuilder.build(d)
            self.assertEqual(res.system, "cmake")
            self.assertIsInstance(res.returncode, int)

    def test_cargo_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
            res = ProjectBuilder.build(d)
            self.assertEqual(res.system, "cargo")

    def test_go_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "go.mod").write_text("module x\n", encoding="utf-8")
            res = ProjectBuilder.build(d)
            self.assertEqual(res.system, "go")


if __name__ == "__main__":
    unittest.main()
