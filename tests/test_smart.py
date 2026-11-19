"""Tests for the tiny commands (b/r/t/up/i), auto-sync, and self-update."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import main
from nupm.manifest import NoviumManifest
from nupm.selfupdate import _current_version, _parse_ver, check_self_update
from nupm.smart import (
    auto_detect_task,
    declared_task,
    detect_run_plan,
    manifest_fingerprint,
    needs_sync,
    stamp_lockfile,
)


class TestSmartSync(unittest.TestCase):
    def test_needs_sync_without_lockfile(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="sync-demo", version="1.0.0").save(p)
            need, reason = needs_sync(p)
            self.assertTrue(need)
            self.assertIn("no lockfile", reason)

    def test_no_manifest_no_sync(self):
        with tempfile.TemporaryDirectory() as td:
            need, reason = needs_sync(Path(td))
            self.assertFalse(need)
            self.assertEqual(reason, "no manifest")

    def test_fingerprint_detects_dependency_change(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            m = NoviumManifest(name="fp-demo", version="1.0.0")
            m.save(p)
            # Fake a lockfile stamped with the current fingerprint.
            (p / "novium.lock.json").write_text(
                json.dumps({"lockfileVersion": 1, "packages": {},
                            "manifestFingerprint": manifest_fingerprint(p)}),
                encoding="utf-8")
            need, _ = needs_sync(p)
            self.assertFalse(need)

            # Mutating the manifest must invalidate the stamp.
            m.dependencies["new-dep"] = "^2.0.0"
            m.save(p)
            # Keep lockfile mtime newer so the mtime heuristic passes and the
            # fingerprint check is the one that must catch the change.
            lock = p / "novium.lock.json"
            os.utime(lock, None)
            need, reason = needs_sync(p)
            self.assertTrue(need)
            self.assertIn("dependencies changed", reason)

    def test_stamp_lockfile_writes_fingerprint(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="stamp-demo", version="1.0.0").save(p)
            (p / "novium.lock.json").write_text(
                json.dumps({"lockfileVersion": 1, "packages": {}}), encoding="utf-8")
            stamp_lockfile(p)
            data = json.loads((p / "novium.lock.json").read_text(encoding="utf-8"))
            self.assertEqual(data["manifestFingerprint"], manifest_fingerprint(p))


class TestRunPlan(unittest.TestCase):
    def test_explicit_run_command_wins(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            m = NoviumManifest(name="plan-demo", version="1.0.0")
            m.ecosystem = {"nupm": {"run": "python app.py", "build": "echo built"}}
            m.save(p)
            plan = detect_run_plan(p)
            self.assertEqual(plan["run_cmd"], "python app.py")
            self.assertEqual(plan["build_cmd"], "echo built")

    def test_file_fallback_cargo(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
            plan = detect_run_plan(p)
            self.assertEqual(plan["system"], "cargo")


class TestTinyCommands(unittest.TestCase):
    def test_aliases_registered(self):
        for argv in (["b", "--help"], ["r", "--help"], ["t", "--help"],
                     ["up", "--help"], ["i", "--help"],
                     ["self-update", "--help"], ["up-self", "--help"],
                     ["build", "--help"], ["run", "--help"], ["test", "--help"]):
            with self.assertRaises(SystemExit) as ctx:
                main(argv)
            self.assertEqual(ctx.exception.code, 0)

    def test_build_no_sync_generic(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            old = os.getcwd()
            try:
                os.chdir(p)
                NoviumManifest(name="b-demo", version="1.0.0").save(p)
                rc = main(["b", "--no-sync"])
                self.assertEqual(rc, 0)
            finally:
                os.chdir(old)

    def test_run_manifest_command(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            old = os.getcwd()
            try:
                os.chdir(p)
                m = NoviumManifest(name="r-demo", version="1.0.0")
                m.ecosystem = {"nupm": {"run": f"{_py()} -c \"print('tiny-r-ok')\""}}
                m.save(p)
                with mock.patch.dict(os.environ, {"NOVIUM_TASK_POLICY": "always"}):
                    rc = main(["r", "--no-sync"])
                self.assertEqual(rc, 0)
            finally:
                os.chdir(old)

    def test_update_stamps_fingerprint(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            old = os.getcwd()
            try:
                os.chdir(p)
                NoviumManifest(name="up-demo", version="1.0.0").save(p)
                rc = main(["up"])
                self.assertEqual(rc, 0)
                data = json.loads((p / "novium.lock.json").read_text(encoding="utf-8"))
                self.assertEqual(data.get("manifestFingerprint"), manifest_fingerprint(p))
            finally:
                os.chdir(old)


def _py() -> str:
    import sys
    return sys.executable


class TestSelfUpdate(unittest.TestCase):
    def test_current_version_nonempty(self):
        self.assertRegex(_current_version(), r"^\d+\.\d+")

    def test_parse_ver_orders(self):
        self.assertGreater(_parse_ver("1.2.0"), _parse_ver("1.1.9"))
        self.assertEqual(_parse_ver("garbage"), (0,))

    def test_check_self_update_offline(self):
        avail, cur, newest = check_self_update("")
        self.assertFalse(avail)
        self.assertEqual(cur, _current_version())


class TestZeroConfigTasks(unittest.TestCase):
    def test_package_json_scripts(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "package.json").write_text(json.dumps({
                "scripts": {"build": "tsc", "test": "jest", "lint": "eslint ."},
            }), encoding="utf-8")
            (p / "package-lock.json").write_text("{}", encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "build"), "npm run build")
            self.assertEqual(declared_task(p, "test"), "npm run test")
            self.assertEqual(declared_task(p, "lint"), "npm run lint")

    def test_package_json_runner_selection(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "package.json").write_text(json.dumps({"scripts": {"start": "node x"}}),
                                            encoding="utf-8")
            (p / "pnpm-lock.yaml").write_text("", encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "run"), "pnpm run start")
            (p / "pnpm-lock.yaml").unlink()
            (p / "yarn.lock").write_text("", encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "run"), "yarn run start")

    def test_makefile_targets(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "Makefile").write_text(
                "all:\n\techo build\n\ntest:\n\techo test\n\n.PHONY: all test\n",
                encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "build"), "make all")
            self.assertEqual(declared_task(p, "test"), "make test")

    def test_cargo_go_cmake_conventions(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "test"), "cargo test")
            self.assertEqual(auto_detect_task(p, "lint"),
                             "cargo clippy --all-targets -- -D warnings")
            (p / "Cargo.toml").unlink()
            (p / "go.mod").write_text("module x\n", encoding="utf-8")
            self.assertEqual(auto_detect_task(p, "test"), "go test ./...")
            (p / "go.mod").unlink()
            (p / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.10)\n",
                                              encoding="utf-8")
            self.assertIn("cmake -S .", auto_detect_task(p, "build"))
            self.assertIn("ctest", auto_detect_task(p, "test"))

    def test_python_conventions(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pyproject.toml").write_text("[build-system]\nrequires=[]\n[tool.pytest.ini_options]\n",
                                              encoding="utf-8")
            (p / "tests").mkdir()
            self.assertEqual(auto_detect_task(p, "test"), "python -m pytest -q")
            self.assertEqual(auto_detect_task(p, "build"), "python -m build")
            self.assertEqual(auto_detect_task(p, "lint"), "")

    def test_declared_task_wins_over_autodetect(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}),
                                            encoding="utf-8")
            m = NoviumManifest(name="x", version="1.0.0")
            m.ecosystem = {"nupm": {"test": "echo declared"}}
            m.save(p)
            self.assertEqual(declared_task(p, "test"), "echo declared")

    def test_detect_run_plan_uses_autodetected_commands(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "package.json").write_text(json.dumps({"scripts": {"build": "tsc",
                                                                     "start": "node app.js"}}),
                                            encoding="utf-8")
            plan = detect_run_plan(p)
            self.assertEqual(plan["build_cmd"], "npm run build")
            self.assertEqual(plan["run_cmd"], "npm run start")


if __name__ == "__main__":
    unittest.main()
