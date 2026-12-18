"""Tests for local registry paths, relative URLs and registry flag plumbing."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from nupm.cli import main
from nupm.registry import PackageRegistry, RegistryError, _is_relative_ref

REPO = Path(__file__).resolve().parent.parent
BUNDLED = REPO / "registry"


class TestRelativeRefs(unittest.TestCase):
    def test_classification(self):
        self.assertTrue(_is_relative_ref("pkgs/a.nupkg"))
        self.assertFalse(_is_relative_ref("file:///C:/a.nupkg"))
        self.assertFalse(_is_relative_ref("https://example/a.nupkg"))
        self.assertFalse(_is_relative_ref("/abs/a.nupkg"))
        self.assertFalse(_is_relative_ref(r"C:\abs\a.nupkg"))


class TestLocalRegistry(unittest.TestCase):
    def test_directory_path_loads_registry_json(self):
        index = PackageRegistry(str(BUNDLED)).load_index()
        self.assertIn("hello-novium", index["packages"])

    def test_bare_windows_path_loads_index(self):
        index = PackageRegistry(str(BUNDLED / "registry.json")).load_index()
        self.assertIn("hello-novium", index["packages"])

    def test_relative_urls_are_resolved_and_options_flattened(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            index = {
                "packages": {"demo": {"1.0.0": {
                    "kind": "lang", "url": "pkgs/demo.nupkg",
                    "options": {"license": "MIT", "header_only": True},
                }}},
            }
            (root / "registry.json").write_text(json.dumps(index), encoding="utf-8")
            data = PackageRegistry(str(root)).load_index()
            entry = data["packages"]["demo"]["1.0.0"]
            self.assertTrue(entry["url"].startswith("file:"))
            self.assertTrue(entry["url"].endswith("pkgs/demo.nupkg"))
            self.assertEqual(entry["license"], "MIT")
            self.assertIs(entry["header_only"], True)

    def test_option_source_label_does_not_shadow_url(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            index = {
                "packages": {
                    "wingetdemo": {"1.0.0": {
                        "kind": "winget", "url": "https://example.com/a.msi",
                        "options": {"source": "winget-pkgs"},
                    }},
                    "registered": {"1.0.0": {
                        "kind": "lang",
                        "options": {"source": "pkgs/registered.nupkg"},
                    }},
                },
            }
            (root / "registry.json").write_text(json.dumps(index), encoding="utf-8")
            data = PackageRegistry(str(root)).load_index()
            winget_entry = data["packages"]["wingetdemo"]["1.0.0"]
            self.assertNotIn("source", winget_entry)
            self.assertEqual(winget_entry["url"], "https://example.com/a.msi")
            reg_entry = data["packages"]["registered"]["1.0.0"]
            self.assertTrue(reg_entry["source"].startswith("file:"))
            self.assertTrue(reg_entry["source"].endswith("pkgs/registered.nupkg"))

    def test_missing_index_reports_clear_error(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(RegistryError):
            PackageRegistry(str(Path(td) / "missing")).load_index()


class TestGlobalRegistryFlag(unittest.TestCase):
    def test_info_honours_global_registry(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main(["--registry", str(BUNDLED), "info", "hello-novium"])
        self.assertEqual(rc, 0)
        self.assertIn("hello-novium", out.getvalue())


if __name__ == "__main__":
    unittest.main()
