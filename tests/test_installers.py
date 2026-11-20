"""Regression guards for the bootstrap installers and repo-local shims."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"


class TestInstallerContents(unittest.TestCase):
    def test_posix_installer_covers_both_entry_points(self):
        text = (SCRIPTS / "install.sh").read_text(encoding="utf-8")
        for required in ("novium-upm.py", "novium.py", "write_shim",
                         "persist_path", "trap cleanup EXIT", "--version"):
            self.assertIn(required, text)
        self.assertIn("smoke test", text)

    def test_windows_installer_covers_both_entry_points(self):
        text = (SCRIPTS / "install.ps1").read_text(encoding="utf-8")
        for required in ("novium-upm.py", "novium.py", "Write-Launchers",
                         "Add-ToPath", "Invoke-Native", "smoke test",
                         "nupm-clone-"):
            self.assertIn(required, text)

    def test_repo_shims_point_at_correct_entrypoints(self):
        nupm = (REPO / "bin" / "nupm").read_text(encoding="utf-8")
        novium = (REPO / "bin" / "novium").read_text(encoding="utf-8")
        self.assertIn("novium-upm.py", nupm)
        self.assertIn("novium.py", novium)
        self.assertNotIn("novium.py", nupm)

    def test_generator_is_deterministic(self):
        script = SCRIPTS / "gen_registry.py"
        self.assertTrue(script.is_file())
        text = script.read_text(encoding="utf-8")
        self.assertIn("ZIP_DEFLATED", text)
        self.assertIn("date_time", text)


class TestWorkflowContents(unittest.TestCase):
    def test_ci_workflow_guards(self):
        text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for required in ("cancel-in-progress: true", "timeout-minutes: 30",
                         'pip install -e ".[dev,signing]"',
                         "pre-commit validate-config", "shell: bash",
                         "--fail-under=97", "Bundled offline registry",
                         "Smoke-test installed launchers"):
            self.assertIn(required, text)
        self.assertNotIn('pip install -e ".[signing]"', text)

    def test_release_workflow_has_single_release_action(self):
        text = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertEqual(text.count("softprops/action-gh-release@v2"), 1)
        self.assertIn("Validate release version against pyproject", text)
        self.assertIn("generate_release_notes: true", text)


class TestInstallerSyntax(unittest.TestCase):
    @unittest.skipUnless(shutil.which("bash"), "bash not available")
    def test_posix_installer_parses(self):
        result = subprocess.run(["bash", "-n", str(SCRIPTS / "install.sh")],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("powershell.exe"), "PowerShell not available")
    def test_windows_installer_parses(self):
        with tempfile.TemporaryDirectory() as td:
            check = Path(td) / "check.ps1"
            check.write_text(
                "$t=$null\n$e=$null\n"
                f"[void][System.Management.Automation.Language.Parser]::ParseFile('{SCRIPTS / 'install.ps1'}',[ref]$t,[ref]$e)\n"
                "if ($e.Count -gt 0) { $e | ForEach-Object { $_.Message }; exit 1 }\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(check)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
