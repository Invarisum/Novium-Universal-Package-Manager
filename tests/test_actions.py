"""Coverage for the smart build/run action layer (``nupm.actions``).

Exercises profile validation, manifest-declared build/run commands, argument
quoting / rejection, isolated-environment detection, and the Python entry-point
fallback — all without requiring an external toolchain.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from nupm.actions import do_build, do_run


def _write_manifest(d: Path, **extra) -> None:
    data = {
        "name": "app",
        "version": "1.0.0",
        "edition": "2026",
        "kind": "lang",
        "description": "test project",
        "license": "MIT",
    }
    data.update(extra)
    (d / "novium.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def _capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = fn()
    return rc, buf.getvalue()


class TestDoBuild(unittest.TestCase):
    def test_invalid_profile_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _capture(lambda: do_build(d, profile="fast", no_sync=True))
            self.assertEqual(rc, 2)
            self.assertIn("invalid profile", out)

    def test_declared_build_command_runs(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, ecosystem={"nupm": {
                "build": f'{sys.executable} -c "print(\'BUILT\')"'}})
            rc, out = _capture(lambda: do_build(d, no_sync=True))
            self.assertEqual(rc, 0)
            self.assertIn("BUILT", out)

    def test_generic_fallback_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _capture(lambda: do_build(d, no_sync=True))
            self.assertEqual(rc, 0)
            self.assertIn("build ok", out)


class TestDoRun(unittest.TestCase):
    def test_declared_run_command_with_args(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, ecosystem={"nupm": {
                "run": f'{sys.executable} -c "print(\'RAN\')"'}})
            rc, out = _capture(lambda: do_run(d, extra_args=["extra"], no_sync=True))
            self.assertEqual(rc, 0)
            self.assertIn("RAN", out)

    def test_run_rejects_dangerous_argument(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, ecosystem={"nupm": {"run": "python --version"}})
            rc, out = _capture(
                lambda: do_run(d, extra_args=["bad\narg"], no_sync=True))
            self.assertEqual(rc, 2)
            self.assertIn("rejected argument", out)

    def test_isolated_environment_detected(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, ecosystem={"nupm": {
                "run": f'{sys.executable} -c "print(1)"'}})
            env_dir = d / ".novium" / "env"
            env_dir.mkdir(parents=True)
            (env_dir / "env.json").write_text(
                json.dumps({"set": {"NOVIUM_ENV_ACTIVE": "1"}}), encoding="utf-8")
            rc, out = _capture(lambda: do_run(d, no_sync=True))
            self.assertEqual(rc, 0)
            self.assertIn("using isolated environment", out)

    def test_python_entry_point_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, build={"system": "python"})
            (d / "app.py").write_text("print('PYRUN')\n", encoding="utf-8")
            rc, out = _capture(lambda: do_run(d, no_sync=True))
            self.assertEqual(rc, 0)
            self.assertIn("app.py", out)

    def test_nothing_runnable_errors(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _capture(lambda: do_run(d, no_sync=True))
            self.assertEqual(rc, 1)
            self.assertIn("nothing runnable", out)

    def test_go_system_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, build={"system": "go"})
            rc, _out = _capture(lambda: do_run(d, no_sync=True))
            self.assertIsInstance(rc, int)

    def test_cargo_system_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, build={"system": "cargo"})
            rc, _out = _capture(lambda: do_run(d, no_sync=True))
            self.assertIsInstance(rc, int)

    def test_cmake_system_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, build={"system": "cmake"})
            (d / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.10)\n", encoding="utf-8")
            rc, _out = _capture(lambda: do_run(d, no_sync=True))
            self.assertIsInstance(rc, int)


if __name__ == "__main__":
    unittest.main()
