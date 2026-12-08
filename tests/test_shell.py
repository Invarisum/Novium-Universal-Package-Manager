"""Tests for ``nupm shell init`` (shim overrides and $env: control)."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import cli, shell


class TestShellRender(unittest.TestCase):
    def test_powershell_shim_mode_controls_env_and_shims(self):
        text = shell.render("powershell")
        self.assertIn(shell.BEGIN, text)
        self.assertIn(shell.END, text)
        self.assertIn("$env:NOVIUM_", text)
        self.assertIn("function global:Novium-Env-List", text)
        self.assertIn("function global:Novium-Env-Set", text)
        self.assertIn("function global:Novium-Env-Clear", text)
        self.assertIn("function global:Novium-Which", text)
        self.assertIn("$PSDefaultParameterValues['*:Encoding']", text)
        self.assertIn("function global:nupm", text)
        self.assertIn("function global:novium", text)
        self.assertIn("function global:novium-upm", text)
        self.assertIn("Get-Command nupm -All", text)
        self.assertIn("Application','ExternalScript", text)

    def test_checkout_mode_routes_to_entrypoints(self):
        root = Path("C:/stack/Novium Universal Package Manager")
        text = shell.render("pwsh", root=root)
        self.assertIn(f"$env:NOVIUM_HOME = '{root}'", text)
        self.assertIn("novium-upm.py", text)
        self.assertIn("novium.py", text)
        self.assertNotIn("Get-Command nupm -All", text)

    def test_custom_env_overrides_are_emitted(self):
        text = shell.render("powershell", envs=["NOVIUM_TARGET=novium_n1",
                                                "NOVIUM_OFFLINE=1"])
        self.assertIn("$env:NOVIUM_TARGET = 'novium_n1'", text)
        self.assertIn("$env:NOVIUM_OFFLINE = '1'", text)

    def test_env_assignment_parsing(self):
        self.assertEqual(shell.parse_env_assignment("A=b=c"), ("A", "b=c"))
        self.assertEqual(shell.parse_env_assignment("A"), ("A", ""))
        with self.assertRaises(ValueError):
            shell.parse_env_assignment("=oops")

    def test_bash_rendering(self):
        text = shell.render("bash")
        self.assertIn("novium_env_list()", text)
        self.assertIn("nupm() { command nupm \"$@\"; }", text)
        self.assertIn(shell.END, text)

    def test_unsupported_shell(self):
        with self.assertRaises(ValueError):
            shell.render("fish")

    def test_discover_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "novium.py").write_text("", encoding="utf-8")
            (root / "novium-upm.py").write_text("", encoding="utf-8")
            nested = root / "a" / "b"
            nested.mkdir(parents=True)
            self.assertEqual(shell.discover_root(nested), root.resolve())


class TestShellHelpers(unittest.TestCase):
    def test_discover_root_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(shell.discover_root(Path(td)))

    def test_resolve_root_explicit_and_env(self):
        with tempfile.TemporaryDirectory() as td:
            explicit = shell.resolve_root(td)
            self.assertEqual(explicit, Path(td).resolve())
            with mock.patch.dict(os.environ, {"NOVIUM_HOME": td}):
                self.assertEqual(shell.resolve_root(), Path(td).resolve())

    def test_default_python_falls_back_to_which(self):
        with (mock.patch.object(shell.sys, "executable", "not-a-real-python"),
              mock.patch.object(shell.shutil, "which", lambda name: "found-python")):
            self.assertEqual(shell._default_python(), "found-python")
        with (mock.patch.object(shell.sys, "executable", "not-a-real-python"),
              mock.patch.object(shell.shutil, "which", lambda name: None)):
            self.assertEqual(shell._default_python(), "python")

    def test_python_parts_resolves_missing_executable(self):
        with mock.patch.object(shell.shutil, "which", lambda name: "resolved-python"):
            self.assertEqual(shell._python_parts("missing-exe"), ("resolved-python", []))

    def test_default_profiles(self):
        self.assertTrue(shell.default_profile("pwsh").name.endswith(".ps1"))
        self.assertTrue(shell.default_profile("powershell").name == "profile.ps1")
        self.assertEqual(shell.default_profile("zsh").name, ".zshrc")
        self.assertEqual(shell.default_profile("bash").name, ".bashrc")

    def test_render_normalizes_shell_name(self):
        self.assertIn(shell.BEGIN, shell.render("  PWSH  "))

    def test_posix_checkout_mode_and_escaping(self):
        root = Path("/tmp/stack/it's here")
        text = shell.render("zsh", envs=["NOVIUM_REGISTRY=O'Brien"], root=root)
        self.assertIn("export NOVIUM_REGISTRY='O'\\''Brien'", text)
        self.assertIn("nupm()", text)
        self.assertIn("novium.py", text)


class TestShellInstall(unittest.TestCase):
    def test_install_is_idempotent_and_preserves_profile(self):
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile.ps1"
            profile.write_text("# my own profile\n", encoding="utf-8")
            snippet = shell.render("powershell")
            shell.install(snippet, profile)
            shell.install(snippet, profile)
            text = profile.read_text(encoding="utf-8")
            self.assertEqual(text.count(shell.BEGIN), 1)
            self.assertEqual(text.count(shell.END), 1)
            self.assertIn("# my own profile", text)


class TestShellCli(unittest.TestCase):
    def test_prints_snippet(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["shell", "init", "powershell"])
        self.assertEqual(rc, 0)
        self.assertIn(shell.BEGIN, out.getvalue())

    def test_installs_to_profile(self):
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "profile.ps1"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["shell", "init", "powershell", "--install",
                               "--profile", str(profile)])
            self.assertEqual(rc, 0)
            self.assertIn(shell.BEGIN, profile.read_text(encoding="utf-8"))
            self.assertIn("installed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
