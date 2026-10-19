import unittest

from nupm.manifest import DependencySpec, SemVer
from nupm.resolver import DependencyResolver, ResolverError


class TestResolver(unittest.TestCase):
    def setUp(self):
        self.registry = {
            "core": {
                "1.0.0": {"kind": "lang", "source": "file:///core-1.0.0.nupkg", "checksum": "abc1", "dependencies": {}},
                "1.1.0": {"kind": "lang", "source": "file:///core-1.1.0.nupkg", "checksum": "abc2", "dependencies": {}},
                "2.0.0": {"kind": "lang", "source": "file:///core-2.0.0.nupkg", "checksum": "abc3", "dependencies": {}},
            },
            "math": {
                "1.0.0": {"kind": "lang", "source": "file:///math-1.0.0.nupkg", "checksum": "math1", "dependencies": {"core": "^1.0.0"}},
            },
            "tensor": {
                "1.0.0": {"kind": "cabi", "source": "file:///tensor-1.0.0.nupkg", "checksum": "tens1", "dependencies": {"math": "^1.0.0"}},
            },
            "bad_a": {
                "1.0.0": {"kind": "lang", "source": "file:///a.nupkg", "checksum": "a", "dependencies": {"bad_b": "1.0.0"}},
            },
            "bad_b": {
                "1.0.0": {"kind": "lang", "source": "file:///b.nupkg", "checksum": "b", "dependencies": {"bad_a": "1.0.0"}},
            },
        }

    def test_single_resolution(self):
        resolver = DependencyResolver()
        roots = [DependencySpec("core", "^1.0.0")]
        plan = resolver.resolve(roots, available_packages=self.registry)

        self.assertEqual(len(plan.nodes), 1)
        self.assertEqual(plan.nodes[0].name, "core")
        self.assertEqual(plan.nodes[0].version, SemVer(1, 1, 0))

    def test_transitive_topological_resolution(self):
        resolver = DependencyResolver()
        roots = [DependencySpec("tensor", "1.0.0", kind="cabi")]
        plan = resolver.resolve(roots, available_packages=self.registry)

        # Installation order should be: core -> math -> tensor
        names = [n.name for n in plan.nodes]
        self.assertEqual(names, ["core", "math", "tensor"])
        self.assertEqual(plan.chosen["core"], SemVer(1, 1, 0))

    def test_circular_dependency(self):
        resolver = DependencyResolver()
        roots = [DependencySpec("bad_a", "1.0.0")]
        with self.assertRaises(ResolverError) as ctx:
            resolver.resolve(roots, available_packages=self.registry)
        self.assertIn("Circular dependency detected", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
