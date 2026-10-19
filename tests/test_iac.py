"""Infrastructure-as-Code validation (validated in-tree, no pixi needed).

The `nupm h` gate and these tests parse the declarative environment files
directly (TOML/YAML), so the IaC is machine-checked even on machines without
the `pixi` or `docker` binaries installed.
"""
import tempfile
import unittest
from pathlib import Path

from nupm.harden import audit_iac, harden_project
from nupm.manifest import NoviumManifest

REPO = Path(__file__).resolve().parents[1]

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:
        tomllib = None

try:
    import yaml
except ModuleNotFoundError:
    yaml = None


def _toml(path: Path) -> dict:
    with path.open("rb") as fh:
        return tomllib.load(fh)


@unittest.skipUnless(tomllib, "no TOML reader available")
class TestPixiManifest(unittest.TestCase):
    def test_pixi_toml_is_valid_and_complete(self):
        data = _toml(REPO / "pixi.toml")
        self.assertTrue(data["project"]["name"])
        self.assertTrue(data["project"]["platforms"])
        tasks = data["tasks"]
        for key in ("test", "harden", "lock-verify", "env-create"):
            self.assertIn(key, tasks)
        for name, cmd in tasks.items():
            self.assertIsInstance(cmd, str, f"task {name} must be a string")
            self.assertTrue(cmd.strip(), f"task {name} is empty")

    def test_pixi_version_matches_pyproject(self):
        pixi = _toml(REPO / "pixi.toml")["project"]["version"]
        py = _toml(REPO / "pyproject.toml")["project"]["version"]
        self.assertEqual(pixi, py, "pixi.toml / pyproject.toml versions drifted")

    def test_pyproject_exposes_entry_points(self):
        scripts = _toml(REPO / "pyproject.toml")["project"]["scripts"]
        self.assertIn("nupm", scripts)
        self.assertIn("novium-upm", scripts)


@unittest.skipUnless(yaml, "PyYAML not available")
class TestPreCommitConfig(unittest.TestCase):
    def test_config_is_valid_and_uses_local_hooks(self):
        data = yaml.safe_load(
            (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        repos = data.get("repos", [])
        self.assertTrue(repos)
        # No remote repos: every hook runs the tools from the `dev` extra, so
        # `pre-commit run` needs no network and mirrors CI exactly.
        for repo in repos:
            self.assertEqual(repo.get("repo"), "local")
        ids = {h["id"] for repo in repos for h in repo["hooks"]}
        for expected in ("ruff", "mypy", "harden", "tests"):
            self.assertIn(expected, ids)
        for repo in repos:
            for hook in repo["hooks"]:
                self.assertTrue(hook.get("entry"), f"hook {hook['id']} has no entry")

    def test_pre_push_hooks_have_stages(self):
        data = yaml.safe_load(
            (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        hooks = {h["id"]: h for repo in data["repos"] for h in repo["hooks"]}
        self.assertEqual(hooks["harden"].get("stages"), ["pre-push"])
        self.assertEqual(hooks["tests"].get("stages"), ["pre-push"])


@unittest.skipUnless(yaml, "PyYAML not available")
class TestComposeFile(unittest.TestCase):
    def test_compose_defines_services(self):
        data = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
        services = data.get("services", {})
        for expected in ("upm", "ci", "registry"):
            self.assertIn(expected, services)


class TestDockerfile(unittest.TestCase):
    def test_dockerfile_has_from(self):
        text = (REPO / "Dockerfile").read_text(encoding="utf-8", errors="replace")
        self.assertRegex(text, r"(?im)^\s*FROM\s+\S")


class TestHardenValidatesIac(unittest.TestCase):
    def test_no_iac_findings_in_repo(self):
        findings = audit_iac(REPO)
        self.assertEqual([f.title for f in findings], [])

    def test_harden_passes_when_no_iac_declared(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="iac", version="1.0.0").save(p)
            rep = harden_project(p, workspace_audit=False)
            self.assertFalse(rep.failed)

    def test_broken_pixi_toml_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pixi.toml").write_text("[project]\nname =\n", encoding="utf-8")
            findings = audit_iac(p)
            self.assertTrue(any(f.title == "pixi.toml" for f in findings))

    def test_pixi_task_must_be_a_string(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pixi.toml").write_text(
                "[project]\nname = 'x'\n[tasks]\nbad = 3\n", encoding="utf-8")
            findings = audit_iac(p)
            self.assertTrue(any("bad" in f.details for f in findings))

    def test_compose_without_services_is_flagged(self):
        if not yaml:
            self.skipTest("PyYAML not available")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "docker-compose.yml").write_text("version: '3'\n", encoding="utf-8")
            findings = audit_iac(p)
            self.assertTrue(any(f.title == "docker-compose.yml" for f in findings))

    def test_dockerfile_without_from_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "Dockerfile").write_text("RUN echo hi\n", encoding="utf-8")
            findings = audit_iac(p)
            self.assertTrue(any(f.title == "Dockerfile" for f in findings))


if __name__ == "__main__":
    unittest.main()
