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


class TestResolverLookups(unittest.TestCase):
    def test_plan_lookup_helpers(self):
        plan = DependencyResolver().resolve(
            [DependencySpec("core", "1.0.0")], available_packages={
                "core": {"1.0.0": {"kind": "lang", "source": "x", "checksum": "c"}}})
        self.assertIsNotNone(plan.by_name("core"))
        self.assertIsNone(plan.by_name("missing"))
        self.assertIsNotNone(plan.by_key("lang", "core"))
        self.assertIsNone(plan.by_key("cabi", "core"))

    def test_kind_qualified_lookup_buckets(self):
        meta = {"1.0.0": {"kind": "lang", "source": "x", "checksum": "c"}}
        # Canonical "kind:name" bucket.
        plan = DependencyResolver().resolve(
            [DependencySpec("libcore", "1.0.0")],
            available_packages={"lang:libcore": meta})
        self.assertEqual(len(plan.nodes), 1)
        # Legacy "name:kind" bucket.
        plan = DependencyResolver().resolve(
            [DependencySpec("libcore", "1.0.0")],
            available_packages={"libcore:lang": meta})
        self.assertEqual(len(plan.nodes), 1)

    def test_provider_used_when_registry_has_no_metadata(self):
        def provider(name, kind):
            return {"1.0.0": {"kind": kind or "lang", "source": "x", "checksum": "c"}}

        plan = DependencyResolver(provider).resolve([DependencySpec("fromprov", "1.0.0")])
        self.assertEqual(plan.nodes[0].name, "fromprov")

    def test_provider_exception_is_tolerated(self):
        def provider(name, kind):
            raise RuntimeError("offline")

        with self.assertRaises(ResolverError):
            DependencyResolver(provider).resolve([DependencySpec("x", "1.0.0")])


    def test_lookup_skips_unusable_entries(self):
        # Empty name bucket -> qualified buckets -> no provider.
        with self.assertRaises(ResolverError):
            DependencyResolver().resolve(
                [DependencySpec("x", "1.0.0")], available_packages={"x": {}})
        # Name bucket without metadata, then qualified bucket without metadata.
        with self.assertRaises(ResolverError):
            DependencyResolver().resolve(
                [DependencySpec("x", "1.0.0")],
                available_packages={"x": {"1.0.0": {"plain": 1}},
                                    "lang:x": {"1.0.0": {"plain": 1}}})
        # Provider returning a non-dict is ignored.
        with self.assertRaises(ResolverError):
            DependencyResolver(lambda name, kind: []).resolve(
                [DependencySpec("x", "1.0.0")])


if __name__ == "__main__":
    unittest.main()
