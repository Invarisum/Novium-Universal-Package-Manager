"""Tests for the cross-platform C/C++ package layout support (``nupm.cpp``)."""
import json
import tempfile
import unittest
from pathlib import Path

from nupm.cpp import (
    discover_layout,
    library_extensions,
    normalize_library_name,
    render_pkgconfig,
    write_pkgconfig,
)


class TestLibraryExtensions(unittest.TestCase):
    def test_windows(self):
        self.assertEqual(library_extensions("windows")[0], ".dll")

    def test_macos(self):
        self.assertIn(".dylib", library_extensions("macos"))

    def test_linux(self):
        self.assertEqual(library_extensions("linux")[0], ".so")

    def test_unknown_falls_back(self):
        self.assertIn(".so", library_extensions("plan9"))


class TestNormalizeLibraryName(unittest.TestCase):
    def test_versioned_so(self):
        self.assertEqual(normalize_library_name("libz.so.1.2.3"), "z")

    def test_plain_so(self):
        self.assertEqual(normalize_library_name("libssl.so"), "ssl")

    def test_dll(self):
        self.assertEqual(normalize_library_name("zlib.dll"), "zlib")

    def test_static_archive(self):
        self.assertEqual(normalize_library_name("libfoo.a"), "foo")

    def test_msvc_import_lib(self):
        self.assertEqual(normalize_library_name("foo.lib"), "foo")

    def test_dylib(self):
        self.assertEqual(normalize_library_name("libbar.dylib"), "bar")

    def test_path_is_stripped(self):
        self.assertEqual(normalize_library_name("a/b/libqux.so"), "qux")


class TestDiscoverLayout(unittest.TestCase):
    def test_conventional_layout(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            (pkg / "include").mkdir(parents=True)
            (pkg / "include" / "foo.h").write_text("/* */")
            (pkg / "lib").mkdir()
            (pkg / "lib" / "libfoo.so").write_bytes(b"\x7fELF")
            layout = discover_layout(pkg)
            self.assertEqual(len(layout.include_dirs), 1)
            self.assertTrue(layout.include_dirs[0].endswith("include"))
            self.assertIn("foo", layout.libraries)
            self.assertFalse(layout.header_only)

    def test_header_only(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            (pkg / "include").mkdir(parents=True)
            (pkg / "include" / "bar.hpp").write_text("//")
            layout = discover_layout(pkg)
            self.assertTrue(layout.header_only)
            self.assertEqual(layout.libraries, [])

    def test_explicit_library_option_honoured_without_file(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            pkg.mkdir()
            layout = discover_layout(
                pkg, {"include": "include", "library": "build/libacme.dll"})
            self.assertIn("libacme", layout.libraries)

    def test_flags_defines_and_symbols(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            (pkg / "include").mkdir(parents=True)
            layout = discover_layout(pkg, {
                "cflags": ["-fPIC"],
                "defines": ["NDEBUG", "-DFOO"],
                "symbols": ["acme_init", "acme_init"],
            })
            self.assertIn("-fPIC", layout.c_flags)
            self.assertIn("-DNDEBUG", layout.c_flags)
            self.assertIn("-DFOO", layout.c_flags)
            self.assertEqual(layout.symbols, ["acme_init"])

    def test_empty_package_falls_back_to_root(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            pkg.mkdir()
            layout = discover_layout(pkg)
            self.assertEqual(len(layout.include_dirs), 1)
            self.assertTrue(layout.header_only)


class TestPkgConfig(unittest.TestCase):
    def test_render(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            (pkg / "include").mkdir(parents=True)
            (pkg / "lib").mkdir()
            (pkg / "lib" / "libfoo.so").write_bytes(b"x")
            layout = discover_layout(pkg)
            text = render_pkgconfig("foo", "1.2.3", layout, "Foo library")
            self.assertIn("Name: foo", text)
            self.assertIn("Version: 1.2.3", text)
            self.assertIn("Description: Foo library", text)
            self.assertIn("-lfoo", text)
            self.assertIn("-I", text)

    def test_write_pkgconfig(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            (pkg / "include").mkdir(parents=True)
            (pkg / "lib").mkdir()
            (pkg / "lib" / "libfoo.a").write_bytes(b"x")
            layout = discover_layout(pkg)
            out = write_pkgconfig(pkg, "foo", "2.0.0", layout)
            self.assertIsNotNone(out)
            pc = Path(out) / "foo.pc"
            self.assertTrue(pc.is_file())
            self.assertIn("Version: 2.0.0", pc.read_text(encoding="utf-8"))

    def test_write_skips_empty_layout(self):
        with tempfile.TemporaryDirectory() as td:
            from nupm.cpp import CLayout
            self.assertIsNone(write_pkgconfig(Path(td), "x", "1.0.0", CLayout()))


class TestCabiHandlerIntegration(unittest.TestCase):
    def test_cdeps_includes_pkgconfig_dirs(self):
        from nupm.handlers.cabi_handler import CAbiHandler
        from nupm.manifest import SemVer
        from nupm.resolver import ResolvedNode

        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            store = project / ".novium" / "packages" / "foo" / "1.0.0"
            (store / "include").mkdir(parents=True)
            (store / "include" / "foo.h").write_text("/* */")
            (store / "lib").mkdir()
            (store / "lib" / "libfoo.so").write_bytes(b"\x7fELF")
            node = ResolvedNode(name="foo", version=SemVer(1, 0, 0), kind="cabi",
                                source="", checksum="c")
            CAbiHandler().post_install(project, [node])
            data = json.loads(
                (project / ".novium-cdeps.json").read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], "1.1")
            self.assertIn("foo", data["libraries"])
            self.assertTrue(data["pkgconfig_dirs"])


if __name__ == "__main__":
    unittest.main()
