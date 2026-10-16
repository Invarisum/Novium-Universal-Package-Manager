import unittest
from pathlib import Path
import tempfile
from nupm.manifest import SemVer, VersionConstraint, NoviumManifest, DependencySpec


class TestManifest(unittest.TestCase):
    def test_semver_parsing(self):
        v = SemVer.parse("1.2.3")
        self.assertEqual(v.major, 1)
        self.assertEqual(v.minor, 2)
        self.assertEqual(v.patch, 3)
        self.assertEqual(str(v), "1.2.3")

        v_pre = SemVer.parse("2.0.0-alpha.1")
        self.assertEqual(v_pre.major, 2)
        self.assertEqual(v_pre.prerelease, "alpha.1")

    def test_semver_comparisons(self):
        v1 = SemVer.parse("1.0.0")
        v2 = SemVer.parse("1.2.0")
        v3 = SemVer.parse("2.0.0")

        self.assertTrue(v1 < v2)
        self.assertTrue(v2 < v3)
        self.assertTrue(v3 > v1)
        self.assertEqual(v1, SemVer.parse("1.0.0"))

    def test_version_constraints(self):
        c_caret = VersionConstraint("^1.2.0")
        self.assertTrue(c_caret.satisfies(SemVer.parse("1.2.0")))
        self.assertTrue(c_caret.satisfies(SemVer.parse("1.3.5")))
        self.assertFalse(c_caret.satisfies(SemVer.parse("2.0.0")))
        self.assertFalse(c_caret.satisfies(SemVer.parse("1.1.9")))

        c_tilde = VersionConstraint("~1.2.0")
        self.assertTrue(c_tilde.satisfies(SemVer.parse("1.2.4")))
        self.assertFalse(c_tilde.satisfies(SemVer.parse("1.3.0")))

        c_gte = VersionConstraint(">=2.0.0")
        self.assertTrue(c_gte.satisfies(SemVer.parse("2.0.0")))
        self.assertTrue(c_gte.satisfies(SemVer.parse("2.5.0")))
        self.assertFalse(c_gte.satisfies(SemVer.parse("1.9.9")))

    def test_manifest_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            m = NoviumManifest(
                name="test-pkg",
                version="1.5.0",
                edition="2026",
                kind="cabi",
                description="A test package",
                dependencies={"core": "^1.0.0"},
                c_dependencies=[{"name": "libnovium_runtime", "version": "1.0.0"}],
            )
            saved = m.save(p)
            self.assertTrue(saved.is_file())

            loaded = NoviumManifest.load(p)
            self.assertEqual(loaded.name, "test-pkg")
            self.assertEqual(loaded.version, "1.5.0")
            self.assertEqual(loaded.kind, "cabi")
            self.assertEqual(loaded.dependencies.get("core"), "^1.0.0")
            self.assertEqual(len(loaded.c_dependencies), 1)


if __name__ == "__main__":
    unittest.main()
