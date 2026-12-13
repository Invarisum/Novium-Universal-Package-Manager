"""Offline tests for the software-accounting subsystem and its CLI commands.

Covers :mod:`nupm.software` (tool detection/caching, global + per-project
ledgers, recommendations, delegation and shims) plus the ``software`` /
``toolchain`` handlers in :mod:`nupm.commands` and their routing through
``nupm.cli.main`` / the family CLI.

Everything is hermetic: no network is touched, detection is mocked and every
ledger lives under a temporary ``NOVIUM_HOME``.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import cli, family, software
from nupm.software import (
    LEDGER_NAME,
    TOOLS,
    clear_cache,
    detect_tool,
    detect_tools,
    exec_tool,
    global_ledger_path,
    load_ledger,
    materialize_shims,
    parse_version,
    project_ledger_path,
    project_needs,
    recommend,
    save_ledger,
    scan,
    shim_dir,
)


class _Proc:
    """Minimal stand-in for ``subprocess.CompletedProcess``."""

    def __init__(self, stdout: str = "", stderr: str = "", returncode: int = 0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def _info(name: str, version: str = "1.0.0", path: str | None = None) -> dict:
    spec = TOOLS[name]
    return {
        "name": name,
        "exe": spec.exe,
        "path": path or f"/usr/bin/{spec.exe}",
        "kind": spec.kind,
        "backend": spec.backend,
        "version": version,
        "detected_at": "2026-01-01T00:00:00+00:00",
    }


class SoftwareTestCase(unittest.TestCase):
    """Base class giving every test an isolated home + project + cache."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-software-test-")
        self.home = Path(self.tmp) / "home"
        self.home.mkdir()
        self.novium_home = Path(self.tmp) / "novium_home"
        self.novium_home.mkdir()
        self.project = Path(self.tmp) / "project"
        self.project.mkdir()

        env_patch = mock.patch.dict(
            os.environ, {"NOVIUM_HOME": str(self.novium_home)}, clear=False
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)

        clear_cache()
        self.addCleanup(clear_cache)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    # -- helpers ---------------------------------------------------------
    @property
    def ledger_path(self) -> Path:
        return self.novium_home / LEDGER_NAME

    def _write_global(self, data: dict) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(json.dumps(data), encoding="utf-8")

    def _capture(self, argv: list[str], runner=cli.main):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = runner(argv)
        return rc, out.getvalue(), err.getvalue()

# ---------------------------------------------------------------------------
# 1. Version parsing and tool detection / caching
# ---------------------------------------------------------------------------
class TestDetection(SoftwareTestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("cmake version 3.25.1"), "3.25.1")
        self.assertEqual(parse_version("gcc (GCC) 12.2.0"), "12.2.0")
        self.assertEqual(parse_version("go version go1.21.0 linux/amd64"), "1.21.0")
        self.assertEqual(parse_version("no version here"), "")
        self.assertEqual(parse_version(""), "")
        self.assertEqual(parse_version(None), "")
        self.assertEqual(parse_version("v2.4"), "2.4")

    def test_detect_tool_unknown(self):
        self.assertIsNone(detect_tool("definitely-not-a-tool"))

    def test_detect_tool_not_on_path(self):
        with mock.patch.object(software.shutil, "which", return_value=None) as which:
            self.assertIsNone(detect_tool("cmake"))
        which.assert_called_once_with("cmake")

    def test_detect_tool_version_from_stdout(self):
        with mock.patch.object(software.shutil, "which", return_value="/opt/cmake"), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stdout="cmake version 3.27.9")):
            info = detect_tool("cmake")
        self.assertEqual(info["name"], "cmake")
        self.assertEqual(info["exe"], "cmake")
        self.assertEqual(info["path"], "/opt/cmake")
        self.assertEqual(info["version"], "3.27.9")
        self.assertEqual(info["kind"], "build")
        self.assertEqual(info["backend"], "apt")
        self.assertTrue(info["detected_at"])

    def test_detect_tool_version_from_stderr(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/gcc"), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stderr="gcc (GCC) 11.4.0")):
            self.assertEqual(detect_tool("gcc")["version"], "11.4.0")

    def test_detect_tool_subprocess_failure_yields_empty_version(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/git"), \
             mock.patch.object(software.subprocess, "run",
                               side_effect=OSError("boom")):
            info = detect_tool("git")
        self.assertEqual(info["version"], "")
        self.assertEqual(info["path"], "/usr/bin/git")

    def test_detect_tool_uses_spec_exe_and_version_args(self):
        # go uses ("version",) and apt resolves to the apt-get executable.
        with mock.patch.object(software.shutil, "which",
                               side_effect=lambda exe: f"/usr/bin/{exe}") as which, \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stdout="go version go1.20.1")) as run:
            info = detect_tool("go")
        which.assert_called_once_with("go")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["/usr/bin/go", "version"])
        self.assertEqual(info["version"], "1.20.1")

        with mock.patch.object(software.shutil, "which",
                               return_value="/usr/bin/apt-get") as which, \
             mock.patch.object(software.subprocess, "run", return_value=_Proc()):
            detect_tool("apt")
        which.assert_called_once_with("apt-get")

    def test_detect_tools_subset(self):
        def which(exe):
            return f"/usr/bin/{exe}" if exe in ("cmake", "ninja") else None

        with mock.patch.object(software.shutil, "which", side_effect=which), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stdout="x 3.1.4")):
            result = detect_tools(["ninja", "cmake"])
        self.assertEqual(list(result), ["cmake", "ninja"])  # sorted
        self.assertEqual(result["cmake"]["version"], "3.1.4")

    def test_detect_tools_skips_missing_tools(self):
        # Only cmake is on PATH; the None result exercises the skip branch.
        with mock.patch.object(software.shutil, "which",
                               side_effect=lambda exe: "/usr/bin/cmake" if exe == "cmake" else None), \
             mock.patch.object(software.subprocess, "run", return_value=_Proc()):
            result = detect_tools(["cmake", "git"])
        self.assertEqual(list(result), ["cmake"])

    def test_detect_cache_reused_without_refresh(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/cmake"), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stdout="cmake version 3.1.4")) as run:
            first = detect_tools(["cmake"])
            second = detect_tools(["cmake"])
        self.assertEqual(first, second)
        self.assertIsNot(first, second)  # returns a copy
        self.assertEqual(run.call_count, 1)

    def test_detect_cache_refresh_forces_redetection(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/cmake"), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(stdout="cmake version 3.1.4")) as run:
            detect_tools(["cmake"])
            detect_tools(["cmake"], refresh=True)
        self.assertEqual(run.call_count, 2)

    def test_detect_cache_keyed_by_name_set(self):
        with mock.patch.object(software.shutil, "which",
                               side_effect=lambda exe: f"/usr/bin/{exe}"), \
             mock.patch.object(software.subprocess, "run", return_value=_Proc()) as run:
            detect_tools(["cmake"])
            detect_tools(["ninja"])
        self.assertEqual(run.call_count, 2)

    def test_detect_cache_ttl_expiry(self):
        # First call stores with t=0; second sees t=100 (expired) and re-detects.
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/cmake"), \
             mock.patch.object(software.subprocess, "run", return_value=_Proc()) as run, \
             mock.patch.object(software.time, "monotonic", side_effect=[0.0, 100.0, 100.0]):
            detect_tools(["cmake"])
            detect_tools(["cmake"])
        self.assertEqual(run.call_count, 2)

    def test_clear_cache_forgets_results(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/cmake"), \
             mock.patch.object(software.subprocess, "run", return_value=_Proc()) as run:
            detect_tools(["cmake"])
            clear_cache()
            detect_tools(["cmake"])
        self.assertEqual(run.call_count, 2)


# ---------------------------------------------------------------------------
# 2. Ledger paths / load / save / atomic writes / scan / project_needs
# ---------------------------------------------------------------------------
class TestLedger(SoftwareTestCase):
    def test_global_ledger_path_uses_novium_home(self):
        self.assertEqual(global_ledger_path(), self.novium_home / LEDGER_NAME)

    def test_global_ledger_path_home_fallback(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("pathlib.Path.home", return_value=self.home):
            self.assertEqual(global_ledger_path(), self.home / ".novium" / LEDGER_NAME)

    def test_global_ledger_path_strips_whitespace(self):
        with mock.patch.dict(os.environ, {"NOVIUM_HOME": f"  {self.novium_home}  "}):
            self.assertEqual(global_ledger_path(), self.novium_home / LEDGER_NAME)

    def test_project_ledger_path(self):
        self.assertEqual(project_ledger_path(self.project),
                         self.project / ".novium" / LEDGER_NAME)

    def test_load_ledger_missing(self):
        data = load_ledger(self.novium_home / "missing.json")
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["tools"], {})
        self.assertEqual(data["packages"], {})
        self.assertEqual(data["projects"], {})
        self.assertTrue(data["updated_at"])

    def test_load_ledger_valid(self):
        payload = {"schema_version": 7, "updated_at": "then",
                   "tools": {"cmake": {"version": "3.0"}},
                   "packages": {"lib": "1.0.0"}, "projects": {"/p": {}}}
        self.ledger_path.write_text(json.dumps(payload), encoding="utf-8")
        data = load_ledger(self.ledger_path)
        self.assertEqual(data, payload)

    def test_load_ledger_non_dict_document(self):
        self.ledger_path.write_text("[]", encoding="utf-8")
        self.assertEqual(load_ledger(self.ledger_path)["tools"], {})

    def test_load_ledger_bad_json(self):
        self.ledger_path.write_text("{not json", encoding="utf-8")
        data = load_ledger(self.ledger_path)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["tools"], {})

    def test_load_ledger_repairs_bad_sections(self):
        payload = {"tools": [], "packages": None}  # wrong types + no schema_version
        self.ledger_path.write_text(json.dumps(payload), encoding="utf-8")
        data = load_ledger(self.ledger_path)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["tools"], {})
        self.assertEqual(data["packages"], {})
        self.assertEqual(data["projects"], {})

    def test_save_ledger_atomic_write(self):
        data = load_ledger(self.ledger_path)
        data["tools"]["cmake"] = {"version": "3.25"}
        save_ledger(self.ledger_path, data)
        self.assertTrue(self.ledger_path.is_file())
        on_disk = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["tools"]["cmake"]["version"], "3.25")
        self.assertTrue(on_disk["updated_at"])
        # The temp file was renamed away; only the ledger remains.
        self.assertEqual(sorted(p.name for p in self.novium_home.iterdir()), [LEDGER_NAME])


class TestScan(SoftwareTestCase):
    def test_scan_no_project(self):
        with mock.patch.object(software, "detect_tools", return_value={"cmake": _info("cmake")}):
            ledger = scan(None, save=False)
        self.assertIn("cmake", ledger["tools"])
        info = ledger["tools"]["cmake"]
        self.assertEqual(info["first_detected_at"], info["detected_at"])
        self.assertEqual(info["used_by"], [])
        self.assertEqual(ledger["projects"], {})
        self.assertFalse(self.ledger_path.exists())

    def test_scan_with_project_merges_used_by_and_writes_both_ledgers(self):
        old = _info("cmake")
        old["first_detected_at"] = "2020-01-01T00:00:00+00:00"
        old["used_by"] = ["/other/project"]
        self._write_global({"schema_version": 1, "tools": {"cmake": old},
                            "packages": {}, "projects": {}})
        with mock.patch.object(software, "detect_tools", return_value={"cmake": _info("cmake")}):
            ledger = scan(self.project, save=True)

        info = ledger["tools"]["cmake"]
        self.assertEqual(info["first_detected_at"], "2020-01-01T00:00:00+00:00")
        self.assertEqual(set(info["used_by"]), {"/other/project", str(self.project.resolve())})

        pledger = load_ledger(project_ledger_path(self.project))
        self.assertEqual(pledger["project"], str(self.project.resolve()))
        self.assertEqual(list(pledger["tools"]), ["cmake"])
        self.assertEqual(pledger["packages"], {})

        summary = ledger["projects"][str(self.project.resolve())]
        self.assertEqual(summary["tools"], ["cmake"])
        self.assertEqual(summary["packages"], 0)
        self.assertTrue(summary["seen_at"])
        self.assertTrue(self.ledger_path.is_file())

    def test_scan_does_not_duplicate_used_by(self):
        prior = _info("cmake")
        prior["used_by"] = [str(self.project.resolve())]
        self._write_global({"schema_version": 1, "tools": {"cmake": prior},
                            "packages": {}, "projects": {}})
        with mock.patch.object(software, "detect_tools", return_value={"cmake": _info("cmake")}):
            ledger = scan(self.project, save=False)
        self.assertEqual(ledger["tools"]["cmake"]["used_by"], [str(self.project.resolve())])

    def test_scan_records_project_packages(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"libfoo": "1.2.3"}):
            ledger = scan(self.project, save=True)
        pledger = load_ledger(project_ledger_path(self.project))
        self.assertEqual(pledger["packages"], {"libfoo": "1.2.3"})
        self.assertEqual(ledger["projects"][str(self.project.resolve())]["packages"], 1)

    def test_project_packages_variants(self):
        self.assertEqual(software._project_packages(None), {})
        # Valid lockfile object.
        fake_entry = mock.Mock(name="entry")
        fake_entry.name = "lib"
        fake_entry.version = "2.0.0"
        fake_lock = mock.Mock()
        fake_lock.packages = {"lib": fake_entry}
        with mock.patch("nupm.lockfile.Lockfile.load", return_value=fake_lock):
            self.assertEqual(software._project_packages(self.project), {"lib": "2.0.0"})
        # No lockfile on disk -> empty.
        with mock.patch("nupm.lockfile.Lockfile.load", return_value=None):
            self.assertEqual(software._project_packages(self.project), {})
        # Lock loader failure is swallowed.
        with mock.patch("nupm.lockfile.Lockfile.load",
                        side_effect=RuntimeError("bad lock")):
            self.assertEqual(software._project_packages(self.project), {})


    def test_cached_detections_are_not_shared_between_scans(self):
        with mock.patch.object(software, "detect_tool",
                               side_effect=lambda name: _info(name)):
            detect_tools(["cmake"], refresh=True)
            first = detect_tools(["cmake"])
        first["cmake"]["used_by"] = ["/first/project"]
        with mock.patch.object(software, "detect_tool", return_value=None):
            second = detect_tools(["cmake"])
        self.assertEqual(second["cmake"].get("used_by", []), [])


class TestProjectNeeds(SoftwareTestCase):
    def test_empty_project(self):
        self.assertEqual(project_needs(self.project), {})

    def test_cmake_project(self):
        (self.project / "CMakeLists.txt").write_text("cmake_minimum_required()", encoding="utf-8")
        needs = project_needs(self.project)
        self.assertEqual(set(needs), {"cmake", "gcc", "ninja", "ctest"})
        self.assertEqual(needs["cmake"], "CMakeLists.txt present")
        self.assertIn("Ninja", needs["ninja"])

    def test_cargo_project(self):
        (self.project / "Cargo.toml").write_text("[package]", encoding="utf-8")
        self.assertEqual(set(project_needs(self.project)), {"cargo", "rustc"})

    def test_go_project(self):
        (self.project / "go.mod").write_text("module x", encoding="utf-8")
        self.assertEqual(project_needs(self.project), {"go": "go.mod present"})

    def test_python_project_pyproject_and_setup(self):
        (self.project / "pyproject.toml").write_text("[project]", encoding="utf-8")
        needs = project_needs(self.project)
        self.assertEqual(needs["python"], "Python project")
        self.assertEqual(needs["pip"], "Python dependency installation")
        (self.project / "pyproject.toml").unlink()
        (self.project / "setup.py").write_text("", encoding="utf-8")
        self.assertEqual(set(project_needs(self.project)), {"python", "pip"})

    def test_python_uv_lock(self):
        (self.project / "pyproject.toml").write_text("", encoding="utf-8")
        (self.project / "uv.lock").write_text("", encoding="utf-8")
        self.assertIn("uv", project_needs(self.project))

    def test_makefile_project(self):
        (self.project / "Makefile").write_text("all:", encoding="utf-8")
        self.assertEqual(project_needs(self.project), {"make": "Makefile present"})

    def test_novium_native_files(self):
        (self.project / "thing.nom").write_text("", encoding="utf-8")
        needs = project_needs(self.project)
        self.assertEqual(needs["cmake"], "Novium-language native builds use CMake")
        (self.project / "other.nom").write_text("", encoding="utf-8")
        self.assertIn("cmake", project_needs(self.project))
        # An existing (CMakeLists) reason is not overwritten.
        (self.project / "CMakeLists.txt").write_text("", encoding="utf-8")
        self.assertEqual(project_needs(self.project)["cmake"], "CMakeLists.txt present")


# ---------------------------------------------------------------------------
# 3. Recommendations
# ---------------------------------------------------------------------------
class TestRecommend(SoftwareTestCase):
    def test_recommend_no_project(self):
        with mock.patch.object(software, "detect_tools", return_value={}):
            data = recommend(None)
        self.assertTrue(data["ok"])
        self.assertEqual(data["missing"], [])
        self.assertEqual(data["detected"], {})
        self.assertEqual(data["upgrades"], [])

    def test_recommend_missing_tools(self):
        (self.project / "CMakeLists.txt").write_text("", encoding="utf-8")
        (self.project / "go.mod").write_text("", encoding="utf-8")
        with mock.patch.object(software, "detect_tools",
                               return_value={"gcc": _info("gcc")}):
            data = recommend(self.project)
        self.assertFalse(data["ok"])
        names = {item["name"] for item in data["missing"]}
        self.assertEqual(names, {"cmake", "ninja", "ctest", "go"})
        self.assertIn("gcc", data["detected"])
        cmake = next(i for i in data["missing"] if i["name"] == "cmake")
        self.assertEqual(cmake["kind"], "build")
        self.assertEqual(cmake["backend"], "apt")
        self.assertIn("install", cmake["hint"])

    def test_recommend_unknown_tool_from_needs(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "project_needs",
                               return_value={"mystery": "custom reason"}):
            data = recommend(self.project)
        item = data["missing"][0]
        self.assertEqual(item["kind"], "unknown")
        self.assertEqual(item["backend"], "")
        self.assertEqual(item["hint"], "install mystery")

    def test_recommend_package_upgrade(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"libfoo": "1.0.0"}), \
             mock.patch("nupm.registry.PackageRegistry.get_package_versions",
                        return_value={"1.0.0": {}, "2.0.0": {}}):
            data = recommend(self.project)
        upgrades = [u for u in data["upgrades"] if u["kind"] == "package"]
        self.assertEqual(len(upgrades), 1)
        self.assertEqual(upgrades[0]["name"], "libfoo")
        self.assertEqual(upgrades[0]["current"], "1.0.0")
        self.assertEqual(upgrades[0]["available"], "2.0.0")
        self.assertEqual(upgrades[0]["hint"], "nupm add libfoo@^2.0.0")

    def test_recommend_no_valid_versions(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"libfoo": "1.0.0"}), \
             mock.patch("nupm.registry.PackageRegistry.get_package_versions",
                        return_value={"nonsense": {}}):
            data = recommend(self.project)
        self.assertEqual([u for u in data["upgrades"] if u["kind"] == "package"], [])

    def test_recommend_package_already_current(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"libfoo": "2.0.0"}), \
             mock.patch("nupm.registry.PackageRegistry.get_package_versions",
                        return_value={"1.0.0": {}, "2.0.0": {}}):
            data = recommend(self.project)
        self.assertEqual([u for u in data["upgrades"] if u["kind"] == "package"], [])

    def test_one_bad_version_does_not_suppress_other_upgrades(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"broken": "not-a-version",
                                             "good": "1.0.0"}), \
             mock.patch("nupm.registry.PackageRegistry.get_package_versions",
                        return_value={"2.0.0": {}}):
            data = recommend(self.project)
        package = [u for u in data["upgrades"] if u["kind"] == "package"]
        self.assertEqual([u["name"] for u in package], ["good"])

    def test_recommend_bad_current_version_aborts_suggestions(self):
        ledger = load_ledger(self.ledger_path)
        ledger["tools"]["cmake"] = _info("cmake", version="3.20.0")
        save_ledger(self.ledger_path, ledger)
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch.object(software, "_project_packages",
                               return_value={"libfoo": "not-a-version"}), \
             mock.patch("nupm.registry.PackageRegistry.get_package_versions",
                        return_value={"2.0.0": {}}):
            data = recommend(self.project)
        # SemVer.parse on the bad current version aborts the package block, but
        # tool upgrade suggestions (built afterwards) are still produced.
        self.assertEqual([u for u in data["upgrades"] if u["kind"] == "package"], [])
        self.assertEqual([u["name"] for u in data["upgrades"]], ["cmake"])

    def test_recommend_tool_upgrades_from_ledger(self):
        ledger = load_ledger(self.ledger_path)
        ledger["tools"]["cmake"] = _info("cmake", version="3.20.0")
        ledger["tools"]["mystery"] = _info("cmake", version="1.0.0")  # not a known tool
        save_ledger(self.ledger_path, ledger)
        with mock.patch.object(software, "detect_tools", return_value={}):
            data = recommend(None)
        upgrades = data["upgrades"]
        self.assertEqual(len(upgrades), 1)
        self.assertEqual(upgrades[0]["name"], "cmake")
        self.assertEqual(upgrades[0]["current"], "3.20.0")
        self.assertIn("apt", upgrades[0]["hint"])


# ---------------------------------------------------------------------------
# 4. Delegation + environment
# ---------------------------------------------------------------------------
class TestExecTool(SoftwareTestCase):
    def test_tool_env_no_project(self):
        env = software.tool_env(None)
        self.assertEqual(env, dict(os.environ))
        self.assertEqual(env.get("NOVIUM_HOME"), str(self.novium_home))

    def test_tool_env_with_descriptor(self):
        descriptor = {"vars": {"FOO": "bar"}}
        with mock.patch("nupm.env.EnvironmentManager.load_descriptor",
                        return_value=descriptor) as load, \
             mock.patch("nupm.env.apply_to_environ", return_value={"INJECTED": "yes"}) as apply:
            env = software.tool_env(self.project)
        self.assertEqual(env, {"INJECTED": "yes"})
        load.assert_called_once()
        apply.assert_called_once()
        self.assertIn("NOVIUM_HOME", apply.call_args.args[1])

    def test_tool_env_no_descriptor(self):
        with mock.patch("nupm.env.EnvironmentManager.load_descriptor", return_value=None):
            self.assertEqual(software.tool_env(self.project), dict(os.environ))

    def test_tool_env_descriptor_failure_is_swallowed(self):
        with mock.patch("nupm.env.EnvironmentManager.load_descriptor",
                        side_effect=RuntimeError("bad descriptor")):
            self.assertEqual(software.tool_env(self.project), dict(os.environ))

    def test_exec_tool_unknown(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = exec_tool("not-a-tool", [])
        self.assertEqual(rc, 2)
        self.assertIn("unknown tool", err.getvalue())

    def test_exec_tool_missing_on_path(self):
        with mock.patch.object(software.shutil, "which", return_value=None):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = exec_tool("cmake", ["--version"])
        self.assertEqual(rc, 127)
        self.assertIn("not found on PATH", err.getvalue())

    def test_exec_tool_success_applies_env_and_cwd(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/cmake"), \
             mock.patch.object(software, "tool_env", return_value={"X": "1"}), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(returncode=0)) as run:
            rc = exec_tool("cmake", ["-S", ".", "-B", "build"], self.project)
        self.assertEqual(rc, 0)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["/usr/bin/cmake", "-S", ".", "-B", "build"])
        self.assertEqual(run.call_args.kwargs["cwd"], str(self.project))
        self.assertEqual(run.call_args.kwargs["env"], {"X": "1"})
        self.assertFalse(run.call_args.kwargs["check"])

    def test_exec_tool_no_env_flag(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/git"), \
             mock.patch.object(software, "tool_env") as tool_env, \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(returncode=0)) as run:
            rc = exec_tool("git", ["status"], use_env=False)
        self.assertEqual(rc, 0)
        tool_env.assert_not_called()
        self.assertEqual(run.call_args.kwargs["env"], dict(os.environ))
        self.assertIsNone(run.call_args.kwargs["cwd"])

    def test_exec_tool_subprocess_failure_returncode(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/ctest"), \
             mock.patch.object(software.subprocess, "run",
                               return_value=_Proc(returncode=7)):
            self.assertEqual(exec_tool("ctest", [], use_env=False), 7)

    def test_exec_tool_oserror(self):
        with mock.patch.object(software.shutil, "which", return_value="/usr/bin/make"), \
             mock.patch.object(software.subprocess, "run", side_effect=OSError("denied")):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = exec_tool("make", [], use_env=False)
        self.assertEqual(rc, 1)
        self.assertIn("could not run make", err.getvalue())


# ---------------------------------------------------------------------------
# 5. Shims
# ---------------------------------------------------------------------------
class TestShims(SoftwareTestCase):
    def test_shim_dir(self):
        self.assertEqual(shim_dir(self.project),
                         self.project / ".novium" / "toolchain" / "bin")

    def test_materialize_shims(self):
        detected = {"cmake": _info("cmake", path="/opt/bin/cmake"),
                    "ninja": _info("ninja", path="/opt/bin/ninja")}
        with mock.patch.object(software, "detect_tools", return_value=detected), \
             mock.patch("nupm.env.EnvironmentManager") as mgr:
            written = materialize_shims(self.project)
        mgr.assert_called_once_with(self.project)
        mgr.return_value.create.assert_called_once()
        self.assertEqual(len(written), 4)
        for p in written:
            self.assertTrue(p.is_file(), p)

        cmake = shim_dir(self.project) / "cmake"
        posix = cmake.read_text(encoding="utf-8")
        self.assertIn("#!/bin/sh", posix)
        self.assertIn(f'. "{self.project / ".novium" / "env" / "activate.sh"}"', posix)
        self.assertIn('exec "/opt/bin/cmake" "$@"', posix)

        cmd = (shim_dir(self.project) / "cmake.cmd").read_text(encoding="utf-8")
        self.assertIn("@echo off", cmd)
        self.assertIn('call "', cmd)
        self.assertIn('"/opt/bin/cmake" %*', cmd)

    def test_materialize_shims_env_failure_is_swallowed(self):
        detected = {"git": _info("git", path="/usr/bin/git")}
        with mock.patch.object(software, "detect_tools", return_value=detected), \
             mock.patch("nupm.env.EnvironmentManager.create",
                        side_effect=RuntimeError("env broken")):
            written = materialize_shims(self.project)
        self.assertEqual(len(written), 2)
        self.assertTrue((shim_dir(self.project) / "git").is_file())

    def test_materialize_shims_no_tools(self):
        with mock.patch.object(software, "detect_tools", return_value={}), \
             mock.patch("nupm.env.EnvironmentManager.create"):
            self.assertEqual(materialize_shims(self.project), [])
        self.assertTrue(shim_dir(self.project).is_dir())


# ---------------------------------------------------------------------------
# 6. CLI: software / toolchain handlers
# ---------------------------------------------------------------------------
class TestSoftwareCLI(SoftwareTestCase):
    def test_software_list_json(self):
        ledger = load_ledger(self.ledger_path)
        ledger["tools"]["cmake"] = _info("cmake", version="3.27")
        save_ledger(self.ledger_path, ledger)
        rc, out, _ = self._capture(["software", "list", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertIn("cmake", data["tools"])
        self.assertEqual(data["global_ledger"], str(global_ledger_path()))

    def test_software_list_text(self):
        rc, out, _ = self._capture(["software", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("Global ledger:", out)
        self.assertIn("Project ledger:", out)

    def test_software_scan_json(self):
        with mock.patch.object(software, "detect_tools",
                               return_value={"cmake": _info("cmake")}):
            rc, out, _ = self._capture(
                ["software", "scan", "--path", str(self.project), "--json"]
            )
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["tools"], ["cmake"])
        self.assertEqual(data["project_ledger"], str(project_ledger_path(self.project.resolve())))

    def test_software_scan_text(self):
        with mock.patch.object(software, "detect_tools",
                               return_value={"cmake": _info("cmake")}):
            rc, out, _ = self._capture(["software", "scan", "--path", str(self.project)])
        self.assertEqual(rc, 0)
        self.assertIn("Detected tools: cmake", out)
        self.assertIn("Known projects:", out)

    def test_software_recommend_json(self):
        with mock.patch.object(software, "detect_tools", return_value={}):
            rc, out, _ = self._capture(
                ["software", "recommend", "--path", str(self.project), "--json"]
            )
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_software_recommend_text(self):
        (self.project / "CMakeLists.txt").write_text("", encoding="utf-8")
        with mock.patch.object(software, "detect_tools", return_value={}):
            rc, out, _ = self._capture(
                ["software", "recommend", "--path", str(self.project)]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Missing tools:", out)
        self.assertIn("cmake", out)

    def test_software_list_packages_section(self):
        ledger = load_ledger(self.ledger_path)
        ledger["packages"]["lib"] = "1.0.0"
        save_ledger(self.ledger_path, ledger)
        rc, out, _ = self._capture(["software", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("NUPM packages:", out)
        self.assertIn("lib", out)


class TestToolchainCLI(SoftwareTestCase):
    def test_toolchain_detect_json_after_action(self):
        detected = {"cmake": _info("cmake", version="3.27")}
        with mock.patch.object(software, "detect_tools", return_value=detected) as dt:
            rc, out, _ = self._capture(["toolchain", "detect", "--json"])
        self.assertEqual(rc, 0)
        # Detection uses the TTL/disk caches (paths are part of the disk
        # signature), so a warm daemon answers in milliseconds.
        self.assertFalse(dt.call_args.kwargs.get("refresh", False))
        self.assertEqual(json.loads(out), detected)

    def test_toolchain_list_text_and_not_found(self):
        with mock.patch.object(software, "detect_tools",
                               return_value={"cmake": _info("cmake")}):
            rc, out, _ = self._capture(["toolchain", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("cmake", out)
        self.assertIn("Not found:", out)
        self.assertIn("gcc", out)

    def test_toolchain_exec_tool_flag_with_recovered_json_and_path(self):
        with mock.patch.object(software, "exec_tool", return_value=0) as ex:
            rc, out, _ = self._capture([
                "toolchain", "exec", "--json", "--tool", "cmake",
                "--path", str(self.project), "-S", ".",
            ])
        self.assertEqual(rc, 0)
        ex.assert_called_once_with("cmake", ["-S", "."], self.project.resolve())
        self.assertEqual(out, "")

    def test_toolchain_exec_positional_tool(self):
        with mock.patch.object(software, "exec_tool", return_value=3) as ex:
            rc, _, _ = self._capture(["toolchain", "exec", "ninja", "-j4", "--json"])
        self.assertEqual(rc, 3)
        ex.assert_called_once_with("ninja", ["-j4"], Path(".").resolve())

    def test_toolchain_exec_tool_flag_before_action(self):
        with mock.patch.object(software, "exec_tool", return_value=0) as ex:
            rc, _, _ = self._capture(["toolchain", "--tool", "gcc", "exec"])
        self.assertEqual(rc, 0)
        ex.assert_called_once_with("gcc", [], Path(".").resolve())

    def test_toolchain_exec_needs_tool(self):
        rc, _, err = self._capture(["toolchain", "exec"])
        self.assertEqual(rc, 2)
        self.assertIn("needs a tool name", err)

    def test_toolchain_shims(self):
        paths = [shim_dir(self.project) / "cmake", shim_dir(self.project) / "cmake.cmd"]
        with mock.patch.object(software, "materialize_shims", return_value=paths) as ms:
            rc, out, _ = self._capture(
                ["toolchain", "shims", "--path", str(self.project), "--json"]
            )
        self.assertEqual(rc, 0)
        ms.assert_called_once_with(self.project.resolve())
        self.assertIn("created 2 tool shim(s)", out)

    def test_toolchain_recommend_json(self):
        canned = {"ok": False, "detected": {}, "missing": [{"name": "gcc"}],
                  "upgrades": []}
        with mock.patch.object(software, "recommend", return_value=canned) as rec:
            rc, out, _ = self._capture(
                ["toolchain", "recommend", "--path", str(self.project), "--json"]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), canned)
        rec.assert_called_once()
        self.assertEqual(rec.call_args.args[0], self.project.resolve())

    def test_toolchain_recommend_text(self):
        canned = {"ok": False, "detected": {"cmake": "3.0"},
                  "missing": [{"name": "gcc", "reason": "compiler", "hint": "apt install gcc"}],
                  "upgrades": [{"name": "cmake", "hint": "apt upgrade cmake"}]}
        with mock.patch.object(software, "recommend", return_value=canned):
            rc, out, _ = self._capture(
                ["toolchain", "recommend", "--path", str(self.project)]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Detected tools: cmake", out)
        self.assertIn("upgrade cmake", out)


# ---------------------------------------------------------------------------
# 7. Routing: nupm novium ... and standalone novium ...
# ---------------------------------------------------------------------------
class TestRouting(SoftwareTestCase):
    def test_nupm_novium_software_list(self):
        ledger = load_ledger(self.ledger_path)
        ledger["tools"]["cmake"] = _info("cmake", version="3.27")
        save_ledger(self.ledger_path, ledger)
        rc, out, _ = self._capture(
            ["novium", "--stack", self.tmp, "software", "list", "--json"]
        )
        self.assertEqual(rc, 0)
        self.assertIn("cmake", json.loads(out)["tools"])

    def test_nupm_novium_toolchain_detect(self):
        detected = {"git": _info("git", version="2.40")}
        with mock.patch.object(software, "detect_tools", return_value=detected):
            rc, out, _ = self._capture(
                ["novium", "--stack", self.tmp, "toolchain", "detect", "--json"]
            )
        self.assertEqual(rc, 0)
        self.assertIn("git", json.loads(out))

    def test_standalone_novium_software_list(self):
        ledger = load_ledger(self.ledger_path)
        ledger["packages"]["lib"] = "1.0.0"
        save_ledger(self.ledger_path, ledger)
        rc, out, _ = self._capture(
            ["--stack", self.tmp, "software", "list", "--json"], runner=family.main
        )
        self.assertEqual(rc, 0)
        self.assertIn("lib", json.loads(out)["packages"])

    def test_standalone_novium_toolchain_detect(self):
        detected = {"ninja": _info("ninja", version="1.11")}
        with mock.patch.object(software, "detect_tools", return_value=detected):
            rc, out, _ = self._capture(
                ["--stack", self.tmp, "toolchain", "detect", "--json"],
                runner=family.main,
            )
        self.assertEqual(rc, 0)
        self.assertIn("ninja", json.loads(out))


if __name__ == "__main__":
    unittest.main()
