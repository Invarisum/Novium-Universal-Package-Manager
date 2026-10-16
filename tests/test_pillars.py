"""Pillar conformance tests — the foundation's invariant guard.

These tests assert the *contracts* that make the four pillars trustworthy as
NUPM's foundation, rather than testing individual features:

1. Every domain handler writes to the single canonical store map
   (:data:`nupm.cache.LOCAL_STORE_DIRS`), so environment isolation and
   verification can never point at the wrong directory.
2. The isolated environment exposes the real package stores.
3. The lockfile is byte-reproducible in deterministic mode.
4. The solver's output is always topologically ordered (deps before dependents).
5. The constraint language is complete enough for a real resolver
   (conjunction, disjunction, negation).
"""
import os
import tempfile
import unittest
from pathlib import Path

from nupm.cache import LOCAL_STORE_DIRS, PackageCache, local_store_dir
from nupm.env import EnvironmentManager
from nupm.handlers import registered_handlers
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import DependencySpec, NoviumManifest, SemVer, VersionConstraint
from nupm.resolver import DependencyResolver, ResolvedNode


class TestStoreMapConformance(unittest.TestCase):
    def test_store_map_covers_every_handler(self):
        for kind in registered_handlers():
            self.assertIn(kind, LOCAL_STORE_DIRS, f"{kind} missing from LOCAL_STORE_DIRS")

    def test_every_handler_writes_to_the_canonical_store(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            cache = PackageCache(custom_root=p / "cache")
            for kind, handler in registered_handlers().items():
                node = ResolvedNode(name=f"pkg-{kind}", version=SemVer(1, 2, 3),
                                    kind=kind, source="", checksum="c",
                                    dependencies={}, options={})
                dest = handler.install(node, p, cache)
                expected = local_store_dir(p, kind, f"pkg-{kind}", "1.2.3")
                self.assertEqual(dest.resolve(), expected.resolve(),
                                 f"{kind} handler store drifted from LOCAL_STORE_DIRS")


class TestEnvExposesRealStores(unittest.TestCase):
    def test_env_pythonpath_contains_real_store(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="envconf", version="1.0.0").save(p)
            lock = Lockfile()
            lock.packages["pylib"] = LockEntry(name="pylib", version=SemVer(1, 0, 0),
                                               kind="python", source="s", checksum="c")
            lock.save(p)
            cache = PackageCache(custom_root=p / "cache")
            node = ResolvedNode(name="pylib", version=SemVer(1, 0, 0), kind="python",
                                source="", checksum="c", dependencies={}, options={})
            registered_handlers()["python"].install(node, p, cache)

            desc, _ = EnvironmentManager(p).create(venv=False)
            expected = str(local_store_dir(p, "python", "pylib", "1.0.0"))
            self.assertIn(expected, desc.to_dict()["prepend"]["PYTHONPATH"])


class TestLockfileReproducibility(unittest.TestCase):
    def _lock(self, when: str) -> Lockfile:
        lf = Lockfile()
        lf.generated_at = when
        lf.packages["x"] = LockEntry(name="x", version=SemVer(1, 0, 0), kind="lang",
                                     source="s", checksum="c")
        return lf

    def test_reproducible_mode_is_byte_identical(self):
        a = self._lock("2000-01-01T00:00:00+00:00")
        b = self._lock("2099-12-31T00:00:00+00:00")
        self.assertEqual(a.to_json(reproducible=True), b.to_json(reproducible=True))

    def test_generated_at_present_only_when_asked(self):
        lf = self._lock("2000-01-01T00:00:00+00:00")
        self.assertNotIn("generatedAt", lf.to_dict(reproducible=True))
        self.assertIn("generatedAt", lf.to_dict(reproducible=False))

    def test_env_var_enables_reproducible_mode(self):
        lf = self._lock("2000-01-01T00:00:00+00:00")
        os.environ["NOVIUM_LOCK_DETERMINISTIC"] = "1"
        try:
            self.assertNotIn("generatedAt", lf.to_dict())
        finally:
            del os.environ["NOVIUM_LOCK_DETERMINISTIC"]


class TestSolverTopologicalInvariant(unittest.TestCase):
    def test_dependencies_ordered_before_dependents(self):
        reg = {
            "app": {"1.0.0": {"kind": "lang", "source": "a", "checksum": "a",
                              "dependencies": {"mid": "^1.0.0"}}},
            "mid": {"1.0.0": {"kind": "lang", "source": "m", "checksum": "m",
                              "dependencies": {"base": "^1.0.0"}}},
            "base": {"1.0.0": {"kind": "lang", "source": "b", "checksum": "b",
                               "dependencies": {}}},
        }
        plan = DependencyResolver().resolve([DependencySpec("app", "1.0.0")],
                                            available_packages=reg)
        order = [n.name for n in plan.nodes]
        self.assertLess(order.index("base"), order.index("mid"))
        self.assertLess(order.index("mid"), order.index("app"))


class TestConstraintLanguage(unittest.TestCase):
    def test_conjunction_comma(self):
        c = VersionConstraint(">=1.0.0, <2.0.0")
        self.assertTrue(c.satisfies(SemVer.parse("1.5.0")))
        self.assertFalse(c.satisfies(SemVer.parse("2.0.0")))
        self.assertFalse(c.satisfies(SemVer.parse("0.9.0")))

    def test_conjunction_ampersand(self):
        c = VersionConstraint(">=1.0.0 && <2.0.0")
        self.assertTrue(c.satisfies(SemVer.parse("1.1.0")))

    def test_disjunction(self):
        c = VersionConstraint("^1.0.0 || ^2.0.0")
        self.assertTrue(c.satisfies(SemVer.parse("1.4.0")))
        self.assertTrue(c.satisfies(SemVer.parse("2.1.0")))
        self.assertFalse(c.satisfies(SemVer.parse("3.0.0")))

    def test_negation(self):
        c = VersionConstraint("!=1.2.3")
        self.assertFalse(c.satisfies(SemVer.parse("1.2.3")))
        self.assertTrue(c.satisfies(SemVer.parse("1.2.4")))

    def test_whitespace_after_operator(self):
        self.assertTrue(VersionConstraint(">= 1.0.0").satisfies(SemVer.parse("1.0.0")))


if __name__ == "__main__":
    unittest.main()
