"""v1.0 workflow additions: ci gate, task dispatch, policy, graph, sbom diff,
cache export/import, env run, completion."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import main

# Never depend on a bare `python` being on PATH (it isn't on many Windows PCs).
PY_VERSION_CMD = f'"{sys.executable}" --version'


def _run(argv, cwd: Path) -> tuple[int, str]:
    buf = io.StringIO()
    old = os.getcwd()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf), \
             mock.patch.dict(os.environ, {"NOVIUM_TASK_POLICY": "always"}):
            rc = main(argv)
    finally:
        os.chdir(old)
    return rc, buf.getvalue()


def _write_manifest(d: Path, *, name: str = "app", version: str = "1.0.0",
                    deps: dict | None = None, eco: dict | None = None,
                    extra: dict | None = None) -> None:
    data = {
        "name": name,
        "version": version,
        "edition": "2026",
        "kind": "lang",
        "description": "test project",
        "license": "MIT",
    }
    if deps:
        data["dependencies"] = deps
    if eco:
        data["ecosystem"] = eco
    if extra:
        data.update(extra)
    (d / "novium.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def _write_workspace(root: Path, members: dict) -> None:
    (root / "novium.workspace.json").write_text(
        json.dumps({"workspace": "test-ws", "members": members}, indent=2),
        encoding="utf-8")


class TestGithubActionsContexts(unittest.TestCase):
    """`runner` is only available in steps, never in workflow-level env."""

    def test_cache_path_uses_step_context(self):
        path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"
        text = path.read_text(encoding="utf-8")
        header = text.split("jobs:", 1)[0]
        self.assertNotIn("runner.", header)
        # Use $env:TEMP (always set on Windows) and Add-Content (more
        # reliable than >> redirection on self-hosted runners).
        self.assertNotIn("$env:RUNNER_TEMP", text)
        self.assertIn("$env:TEMP", text)
        self.assertIn("Add-Content", text)
        self.assertIn("$env:GITHUB_ENV", text)


class TestRunnerSelection(unittest.TestCase):
    def test_parallel_runner_setup_documented(self):
        root = Path(__file__).resolve().parent.parent
        script = root / "scripts" / "setup_multiple_runners.ps1"
        doc = root / "docs" / "CI.md"
        assert script.is_file() and doc.is_file()
        text = script.read_text(encoding="utf-8")
        assert "-Count" in text and "--labels" in text and "svc.cmd install" in text

    def test_no_unconditional_bash_steps_on_windows_runner(self):
        import yaml

        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        for name in ("ci.yml", "release.yml"):
            data = yaml.safe_load((root / name).read_text(encoding="utf-8"))
            for job in data["jobs"].values():
                for step in job.get("steps", []):
                    if step.get("shell") == "bash":
                        assert "if" in step, f"unconditional bash step in {name}"

    def test_ci_workflow_uses_matrix_os_runner(self):
        text = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: ${{ matrix.os }}", text)
        self.assertNotIn("macos-latest", text)
        self.assertNotIn("ubuntu-latest", text)

    def test_windows_arm64_job_exists(self):
        import yaml
        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        data = yaml.safe_load((root / "ci.yml").read_text(encoding="utf-8"))
        job = data["jobs"]["test-windows-arm64"]
        self.assertEqual(job["runs-on"], "windows-11-arm")
        steps = " ".join(str(s.get("run", "")) for s in job["steps"])
        self.assertIn("pytest tests/", steps)
        self.assertIn("PROCESSOR_ARCHITECTURE", steps)

    def test_windows_2022_job_exists(self):
        import yaml
        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        data = yaml.safe_load((root / "ci.yml").read_text(encoding="utf-8"))
        job = data["jobs"]["test-windows-2022"]
        self.assertEqual(job["runs-on"], "windows-2022")
        steps = " ".join(str(s.get("run", "")) for s in job["steps"])
        self.assertIn("pytest tests/", steps)
        self.assertIn("OSVersion", steps)

    def test_macos_and_linux_variance_workflows_exist(self):
        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        macos = (root / "ci-macos.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: macos-latest", macos)
        self.assertIn("python -m pytest tests/", macos)
        linux = (root / "ci-linux.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: ${{ matrix.os }}", linux)
        self.assertIn("ubuntu-22.04", linux)

    def test_release_workflow_uses_github_hosted_runners(self):
        text = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: windows-latest", text)
        self.assertIn("runs-on: ubuntu-latest", text)
        self.assertNotIn("self-hosted", text)
        # macOS artifacts are built on a macOS runner (platform-tagged
        # darwin tarball) and handed to the release job like the others.
        self.assertIn("runs-on: macos-latest", text)
        self.assertIn("macos-artifacts", text)
        self.assertIn("needs: [windows, assets, unix, macos]", text)


class TestReleaseWorkflow(unittest.TestCase):
    def test_actions_use_node24_versions_and_python_fallback(self):
        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        for name in ("ci.yml", "release.yml"):
            text = (root / name).read_text(encoding="utf-8")
            assert "actions/checkout@v5" in text
            assert "actions/setup-python@v6" in text
            assert "actions/checkout@v4" not in text
            assert "actions/setup-python@v5" not in text
        release = (root / "release.yml").read_text(encoding="utf-8")
        assert "concurrency:" in release
        assert "cancel-in-progress: true" in release
        assert "actions/cache@v5" in release
        assert "softprops/action-gh-release@v2" in release
        assert "id: pycheck" in release
        assert "actions/cache@v5" in release
        assert "python-runtime" in release
        assert "--cache" in release
        assert "ilammy/msvc-dev-cmd@v1" in release
        wix = (root.parent.parent / "scripts" / "install_wix.ps1").read_text(encoding="utf-8")
        assert "curl.exe" in wix and "foreach ($attempt in 1..3)" in wix
        assert "NOVIUM_PYTHON_URL" in release
        assert "curl.exe" in release
        assert "could not fetch embeddable Python" in release
        # WindowsApps `python` stubs can exit 9009; pycheck must not fail the job.
        assert "exit 0" in release

    def test_default_python_and_optional_signing(self):
        from nupm import engine

        root = Path(__file__).resolve().parent.parent
        assert engine.RECIPES["python"].default_version == "3.13.17"
        assert "3.13.17" in (root / "scripts" / "install.ps1").read_text(
            encoding="utf-8")
        assert "3.13.17" in (root / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8")
        assert "NOVIUM_CODESIGN_PFX" in (root / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8")
        signer = root / "scripts" / "sign_windows_exes.ps1"
        assert signer.is_file() and "signtool" in signer.read_text(encoding="utf-8")

    def test_node24_env_and_artifact_timeouts(self):
        import yaml

        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        for name in ("ci.yml", "release.yml"):
            data = yaml.safe_load((root / name).read_text(encoding="utf-8"))
            assert data["env"]["FORCE_JAVASCRIPT_ACTIONS_TO_NODE24"] is True
        data = yaml.safe_load((root / "release.yml").read_text(encoding="utf-8"))
        # Independent build jobs run in parallel; one publisher job fans them in.
        assert set(data["jobs"]) == {"windows", "assets", "unix", "macos", "release"}
        assert data["jobs"]["windows"]["timeout-minutes"] <= 20
        for name in ("assets", "unix"):
            assert data["jobs"][name]["timeout-minutes"] <= 10
        assert data["jobs"]["release"]["needs"] == ["windows", "assets", "unix", "macos"]
        assert data["jobs"]["release"]["permissions"]["contents"] == "write"
        assert "generate_release_notes: true" not in (root / "release.yml").read_text(encoding="utf-8")
        total_budget = sum(
            data["jobs"][name]["timeout-minutes"] for name in ("windows", "release")
        )
        assert total_budget <= 30  # GitHub-hosted cold builds take longer than the warm local runner
        cache = [s for s in data["jobs"]["windows"]["steps"]
                 if "actions/cache@" in str(s.get("uses", ""))]
        assert cache and "dist/windows" in cache[0]["with"]["path"]
        # Build jobs hand off through GitHub artifacts (GitHub-hosted
        # runners have separate filesystems; no shared staging folder).
        for job in ("windows", "assets", "unix", "macos"):
            uploaded = [s for s in data["jobs"][job]["steps"]
                        if "upload-artifact@" in str(s.get("uses", ""))]
            assert uploaded, f"{job} job must upload artifacts"
        downloaded = [s for s in data["jobs"]["release"]["steps"]
                      if "download-artifact@" in str(s.get("uses", ""))]
        assert len(downloaded) == 4
        assert "release-staging" not in (root / "release.yml").read_text(
            encoding="utf-8")

    def test_release_job_timeout_allows_slow_artifacts(self):
        import yaml

        path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["jobs"]["release"]["timeout-minutes"] <= 10

    def test_release_tag_validation_normalizes_pep440(self):
        path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("python scripts/check_release_version.py", text)
        self.assertIn("pyproject.toml", text)
        self.assertNotIn("<<'PY'", text)
        self.assertIn(
            "prerelease: ${{ contains(steps.version.outputs.version, 'rc') "
            "|| contains(steps.version.outputs.version, 'b') "
            "|| contains(steps.version.outputs.version, 'a') "
            "|| contains(steps.version.outputs.version, 'dev') }}", text)

    def test_release_notes_come_from_changelog(self):
        import yaml

        path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        steps = data["jobs"]["release"]["steps"]
        notes = [s for s in steps
                 if s.get("name") == "Write release notes from CHANGELOG"]
        assert notes, "release workflow must write curated release notes"
        assert "CHANGELOG.md" in notes[0]["run"]
        action = [s for s in steps if "action-gh-release" in str(s.get("uses", ""))]
        assert action and action[0]["with"]["body_path"] == "dist/RELEASE_NOTES.md"
        assert action[0]["with"]["generate_release_notes"] is False

    def test_windows_build_installs_package_metadata(self):
        path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("python -m pip install -e . --no-deps", text)
        self.assertIn("NOVIUM_PYTHON_DIR", text)
        build = (Path(__file__).resolve().parent.parent / "scripts" /
                 "build_windows_installer.py").read_text(encoding="utf-8")
        self.assertIn('"--copy-metadata", "novium-upm"', build)


class TestCiGate(unittest.TestCase):
    def test_ci_passes_and_reports_stages(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _run(["ci", "--no-build", "--no-test", "--no-workspace"], d)
            self.assertEqual(rc, 0)
            self.assertIn("ci: PASS", out)
            self.assertIn("sync", out)

    def test_ci_json_shape(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _run(["ci", "--no-build", "--no-test", "--no-workspace", "--json"], d)
            self.assertEqual(rc, 0)
            # Tolerate trailing non-JSON output (spawned children may write to
            # the redirected stream after the command returned).
            payload = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]
            self.assertTrue(payload["ok"])
            names = {s["stage"] for s in payload["stages"]}
            self.assertIn("lock", names)
            self.assertIn("sbom", names)


class TestTaskDispatch(unittest.TestCase):
    def test_declared_task_aliases(self):
        from nupm.smart import declared_task
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, eco={"nupm": {"lint": PY_VERSION_CMD,
                                             "test": PY_VERSION_CMD}})
            self.assertEqual(declared_task(d, "lint"), PY_VERSION_CMD)
            self.assertEqual(declared_task(d, "test"), PY_VERSION_CMD)
            self.assertEqual(declared_task(d, "clean"), "")

    def test_lint_runs_declared_member_task(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_workspace(root, {"m1": {"path": "m1"}})
            m1 = root / "m1"
            m1.mkdir()
            _write_manifest(m1, name="m1", eco={"nupm": {"lint": PY_VERSION_CMD}})
            rc, out = _run(["lint", "--software", "m1"], root)
            self.assertEqual(rc, 0)
            self.assertIn(PY_VERSION_CMD, out)

    def test_lint_absent_is_noop(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _run(["lint"], d)
            self.assertEqual(rc, 0)
            self.assertIn("no 'ecosystem.nupm.lint'", out)

    def test_clean_runs_declared_member_task(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_workspace(root, {"m1": {"path": "m1"}})
            m1 = root / "m1"
            m1.mkdir()
            _write_manifest(m1, name="m1", eco={"nupm": {"clean": PY_VERSION_CMD}})
            rc, out = _run(["clean", "--software", "m1"], root)
            self.assertEqual(rc, 0)
            self.assertIn(PY_VERSION_CMD, out)


class TestLicensePolicyFile(unittest.TestCase):
    def _lock_with(self, d: Path, name: str, license_name: str) -> None:
        from nupm.lockfile import LockEntry, Lockfile
        from nupm.manifest import SemVer
        lock = Lockfile()
        lock.packages[name] = LockEntry(
            name=name, version=SemVer.parse("1.0.0"), kind="lang",
            source="reg", checksum="a" * 64, options={"license": license_name})
        lock.save(d)

    def test_policy_file_deny_flags(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d, extra={"policy": {"licenses": {"deny": ["GPL-3.0-only"]}}})
            self._lock_with(d, "copyleft", "GPL-3.0-only")
            rc, out = _run(["licenses", "--json"], d)
            self.assertEqual(rc, 1)
            payload = json.loads(out)
            self.assertTrue(payload["violations"])
            self.assertEqual(payload["policy"]["deny"], ["GPL-3.0-only"])

    def test_standalone_policy_file_strict(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            (d / ".novium").mkdir()
            (d / ".novium" / "policy.json").write_text(
                json.dumps({"licenses": {"strict": True}}), encoding="utf-8")
            self._lock_with(d, "mystery", "")
            # empty license -> UNKNOWN -> strict flags it
            self._lock_with(d, "mystery2", "UNKNOWN")
            rc, _out = _run(["licenses"], d)
            self.assertEqual(rc, 1)


class TestWorkspaceGraph(unittest.TestCase):
    def test_graph_json_edges(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_workspace(root, {"m1": {"path": "m1"}, "m2": {"path": "m2"}})
            (root / "m1").mkdir()
            (root / "m2").mkdir()
            _write_manifest(root / "m1", name="acme")
            _write_manifest(root / "m2", name="m2", deps={"acme": "*"})
            rc, out = _run(["workspace", "graph", "--format", "json",
                            "--path", str(root)], root)
            self.assertEqual(rc, 0)
            edges = json.loads(out)["members"]
            self.assertEqual(edges["m2"], ["m1"])
            self.assertEqual(edges["m1"], [])

    def test_graph_dot(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_workspace(root, {"m1": {"path": "m1"}})
            (root / "m1").mkdir()
            _write_manifest(root / "m1", name="m1")
            rc, out = _run(["workspace", "graph", "--path", str(root)], root)
            self.assertEqual(rc, 0)
            self.assertIn("digraph novium_workspace", out)


class TestWorkspaceGraphExtras(unittest.TestCase):
    def _workspace(self, root: Path, nodes, edges) -> None:
        members = {n: {"path": n} for n in nodes}
        _write_workspace(root, members)
        for n in nodes:
            (root / n).mkdir(exist_ok=True)
            deps = dict.fromkeys(edges.get(n, ()), "*")
            _write_manifest(root / n, name=n, deps=deps or None)

    def test_topo_order_respects_edges_random(self):
        import random

        from nupm.workspace import WorkspaceManager
        rng = random.Random(20261018)
        nodes = ["m0", "m1", "m2", "m3", "m4"]
        for _ in range(25):
            edges = {n: [] for n in nodes}
            for i, n in enumerate(nodes):
                for dep in nodes[:i]:
                    if rng.random() < 0.4:
                        edges[n].append(dep)
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                self._workspace(root, nodes, edges)
                ws = WorkspaceManager(root)
                graph = ws.member_graph()
                for n in nodes:
                    self.assertEqual(graph[n], sorted(set(edges[n])))
                order = ws.topo_order()
                self.assertEqual(sorted(order), sorted(nodes))
                pos = {n: i for i, n in enumerate(order)}
                for n in nodes:
                    for dep in edges[n]:
                        self.assertLess(pos[dep], pos[n])

    def test_topo_order_breaks_cycle(self):
        from nupm.workspace import WorkspaceManager
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._workspace(root, ["a", "b"], {"a": ["b"], "b": ["a"]})
            order = WorkspaceManager(root).topo_order()
            self.assertEqual(sorted(order), ["a", "b"])

    def test_explicit_depends_on_and_provides(self):
        from nupm.workspace import WorkspaceManager
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_workspace(root, {
                "m1": {"path": "m1", "dependsOn": ["m2"]},
                "m2": {"path": "m2", "provides": ["acme"]},
                "m3": {"path": "m3"},
            })
            (root / "m1").mkdir()
            (root / "m2").mkdir()
            (root / "m3").mkdir()
            _write_manifest(root / "m1", name="m1")
            _write_manifest(root / "m2", name="m2")
            _write_manifest(root / "m3", name="m3", deps={"acme": "*"})
            graph = WorkspaceManager(root).member_graph()
            self.assertEqual(graph["m1"], ["m2"])
            self.assertEqual(graph["m3"], ["m2"])

    def test_build_selected_skips_missing(self):
        from nupm.workspace import WorkspaceManager
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._workspace(root, ["m0"], {})
            ws = WorkspaceManager(root)
            self.assertEqual(ws.build_selected(["nope"]), {})
            results = ws.build_selected(["m0"])
            self.assertIn("m0", results)

    def test_graph_mermaid_format(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._workspace(root, ["m0", "m1"], {"m1": ["m0"]})
            rc, out = _run(["workspace", "graph", "--format", "mermaid",
                            "--path", str(root)], root)
            self.assertEqual(rc, 0)
            self.assertIn("graph LR", out)
            self.assertIn("m1 --> m0", out)


class TestSbomDiff(unittest.TestCase):
    def _project(self, d: Path, name: str, pkg: str, ver: str) -> None:
        from nupm.lockfile import LockEntry, Lockfile
        from nupm.manifest import SemVer
        _write_manifest(d, name=name)
        lock = Lockfile()
        lock.packages[pkg] = LockEntry(
            name=pkg, version=SemVer.parse(ver), kind="lang",
            source="reg", checksum="b" * 64)
        lock.save(d)

    def test_diff_reports_change_and_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a", Path(td) / "b"
            a.mkdir()
            b.mkdir()
            self._project(a, "app", "lib", "1.0.0")
            self._project(b, "app", "lib", "2.0.0")
            rc, out = _run(["sbom", "--diff", str(a), str(b), "--json"], a)
            self.assertEqual(rc, 1)
            payload = json.loads(out)
            self.assertEqual(payload["changed"][0]["name"], "lib")
            self.assertEqual(payload["changed"][0]["from"], "1.0.0")

    def test_diff_identical_is_zero(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self._project(d, "app", "lib", "1.0.0")
            rc, _out = _run(["sbom", "--diff", str(d), str(d)], d)
            self.assertEqual(rc, 0)


class TestCacheExportImport(unittest.TestCase):
    def test_roundtrip(self):
        from nupm.cache import PackageCache
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src_pkg = tmp / "src"
            src_pkg.mkdir()
            (src_pkg / "hello.txt").write_text("hi", encoding="utf-8")

            c1 = PackageCache(tmp / "c1")
            c1.store_directory("widget", "1.0.0", src_pkg, kind="lang")
            archive = c1.export_archive(tmp / "cache.tar.gz")
            self.assertTrue(archive.is_file())

            c2 = PackageCache(tmp / "c2")
            counts = c2.import_archive(archive)
            self.assertGreaterEqual(counts["packages"], 1)
            self.assertTrue(c2.has("widget", "1.0.0", "lang"))

    def test_import_rejects_escaping_member(self):
        import tarfile

        from nupm.cache import PackageCache
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            evil = tmp / "evil.tar.gz"
            with tarfile.open(evil, "w:gz") as tar:
                payload = tmp / "payload"
                payload.write_text("x", encoding="utf-8")
                tar.add(payload, arcname="../outside.txt")
            c = PackageCache(tmp / "c")
            with self.assertRaises(ValueError):
                c.import_archive(evil)


class TestEnvRun(unittest.TestCase):
    def test_env_run_derives_and_executes(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, out = _run(["env", "run", "--", sys.executable, "-c",
                            "print('ENVE_OK')"], d)
            self.assertEqual(rc, 0)
            self.assertIn("ENVE_OK", out)

    def test_env_run_without_command_errors(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_manifest(d)
            rc, _out = _run(["env", "run"], d)
            self.assertEqual(rc, 2)


class TestCompletion(unittest.TestCase):
    def test_bash(self):
        rc, out = _run(["completion", "bash"], Path.cwd())
        self.assertEqual(rc, 0)
        self.assertIn("complete -F _nupm_completions", out)

    def test_powershell(self):
        rc, out = _run(["completion", "powershell"], Path.cwd())
        self.assertEqual(rc, 0)
        self.assertIn("Register-ArgumentCompleter", out)

    def test_zsh(self):
        rc, out = _run(["completion", "zsh"], Path.cwd())
        self.assertEqual(rc, 0)
        self.assertIn("#compdef nupm", out)


if __name__ == "__main__":
    unittest.main()
