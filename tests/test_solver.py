"""Tests for the v1.1 backtracking dependency solver (Pillar 1)."""
import unittest

from nupm.manifest import DependencySpec, SemVer
from nupm.resolver import DependencyResolver, ResolverError


def _registry():
    return {
        # A@2 needs B@^2; A@1 needs B@^1. Root also pins B@^1 => greedy v1.0 failed.
        "A": {
            "1.0.0": {"kind": "lang", "source": "a1", "checksum": "a1",
                      "dependencies": {"B": "^1.0.0"}},
            "2.0.0": {"kind": "lang", "source": "a2", "checksum": "a2",
                      "dependencies": {"B": "^2.0.0"}},
        },
        "B": {
            "1.0.0": {"kind": "lang", "source": "b1", "checksum": "b1", "dependencies": {}},
            "1.5.0": {"kind": "lang", "source": "b15", "checksum": "b15", "dependencies": {}},
            "2.0.0": {"kind": "lang", "source": "b2", "checksum": "b2", "dependencies": {}},
        },
    }


class TestBacktrackingSolver(unittest.TestCase):
    def test_backtracks_to_older_compatible_version(self):
        resolver = DependencyResolver()
        plan = resolver.resolve(
            [DependencySpec("A", "*"), DependencySpec("B", "^1.0.0")],
            available_packages=_registry(),
        )
        # Greedy picked A@2.0.0 then died on B@^1.0.0. Backtracking picks A@1.0.0.
        self.assertEqual(plan.chosen["A"], SemVer(1, 0, 0))
        self.assertEqual(plan.chosen["B"], SemVer(1, 5, 0))

    def test_prefers_newest_when_unconstrained(self):
        resolver = DependencyResolver()
        plan = resolver.resolve(
            [DependencySpec("B", "*")], available_packages=_registry())
        self.assertEqual(plan.chosen["B"], SemVer(2, 0, 0))

    def test_unsatisfiable_reports_the_conflicting_package(self):
        reg = {
            "X": {"1.0.0": {"kind": "lang", "source": "x", "checksum": "x",
                             "dependencies": {"C": "^2.0.0"}}},
            "C": {"1.0.0": {"kind": "lang", "source": "c1", "checksum": "c1", "dependencies": {}},
                  "2.0.0": {"kind": "lang", "source": "c2", "checksum": "c2", "dependencies": {}}},
        }
        resolver = DependencyResolver()
        with self.assertRaises(ResolverError) as ctx:
            resolver.resolve(
                [DependencySpec("X", "1.0.0"), DependencySpec("C", "^1.0.0")],
                available_packages=reg,
            )
        msg = str(ctx.exception)
        self.assertIn("C", msg)
        self.assertIn("conflict" , msg.lower())

    def test_missing_package_is_reported(self):
        resolver = DependencyResolver()
        with self.assertRaises(ResolverError) as ctx:
            resolver.resolve([DependencySpec("nope", "^1.0.0")], available_packages={})
        self.assertIn("not found", str(ctx.exception))

    def test_cycle_still_detected(self):
        reg = {
            "a": {"1.0.0": {"kind": "lang", "source": "a", "checksum": "a",
                            "dependencies": {"b": "1.0.0"}}},
            "b": {"1.0.0": {"kind": "lang", "source": "b", "checksum": "b",
                            "dependencies": {"a": "1.0.0"}}},
        }
        resolver = DependencyResolver()
        with self.assertRaises(ResolverError) as ctx:
            resolver.resolve([DependencySpec("a", "1.0.0")], available_packages=reg)
        self.assertIn("Circular dependency detected", str(ctx.exception))

    def test_diamond_picks_one_shared_version(self):
        reg = {
            "left": {"1.0.0": {"kind": "lang", "source": "l", "checksum": "l",
                               "dependencies": {"shared": "^1.0.0"}}},
            "right": {"1.0.0": {"kind": "lang", "source": "r", "checksum": "r",
                                "dependencies": {"shared": "^1.2.0"}}},
            "shared": {"1.0.0": {"kind": "lang", "source": "s0", "checksum": "s0", "dependencies": {}},
                       "1.3.0": {"kind": "lang", "source": "s1", "checksum": "s1", "dependencies": {}},
                       "2.0.0": {"kind": "lang", "source": "s2", "checksum": "s2", "dependencies": {}}},
        }
        resolver = DependencyResolver()
        plan = resolver.resolve(
            [DependencySpec("left", "*"), DependencySpec("right", "*")],
            available_packages=reg,
        )
        # Both constraints allow 1.3.0 (and not 2.0.0); newest satisfying wins.
        self.assertEqual(plan.chosen["shared"], SemVer(1, 3, 0))
        self.assertEqual(len(plan.nodes), 3)


if __name__ == "__main__":
    unittest.main()
