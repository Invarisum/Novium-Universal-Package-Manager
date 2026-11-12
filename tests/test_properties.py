"""Property-based tests (hypothesis) for SemVer, constraints, the solver and
workspace dependency ordering.

These complement the seeded/randomized checks in ``test_semver.py`` with
generative coverage: any parsed version round-trips, ordering is a total order,
the comparison operators agree with ``SemVer.cmp``, and — crucially — *any*
plan the solver returns is self-consistent (all constraints satisfied and
topologically ordered). Existence of a solution is not asserted (that would
require an oracle); the invariant is "if it resolves, it is correct".
"""
import json
import random
import tempfile
import unittest
from pathlib import Path

try:
    from hypothesis import given, settings
    from hypothesis import strategies as st

    HAVE_HYPOTHESIS = True
except ImportError:  # pragma: no cover - dev-only dependency
    HAVE_HYPOTHESIS = False
    given = settings = st = None  # type: ignore[assignment]

from nupm.manifest import DependencySpec, SemVer, VersionConstraint
from nupm.solver import SolverError, solve

requires_hypothesis = unittest.skipUnless(HAVE_HYPOTHESIS, "hypothesis not installed")

if HAVE_HYPOTHESIS:
    try:
        FAST = settings(max_examples=60, deadline=None)
    except TypeError:
        # Newer hypothesis removed `deadline`; fall back without it.
        FAST = settings(max_examples=60)

    _ident = st.one_of(
        st.integers(0, 30).map(str),
        st.sampled_from(["alpha", "beta", "rc", "dev"]),
    )
    _prerelease = st.lists(_ident, max_size=3).map(".".join)
    _semver = st.builds(
        SemVer,
        major=st.integers(0, 9),
        minor=st.integers(0, 9),
        patch=st.integers(0, 20),
        prerelease=_prerelease,
    )
else:
    FAST = None  # type: ignore[assignment]


@requires_hypothesis
class TestSemVerProperties(unittest.TestCase):
    @FAST
    @given(_semver)
    def test_str_roundtrip(self, v):
        self.assertEqual(SemVer.parse(str(v)), v)

    @FAST
    @given(_semver, _semver)
    def test_total_order_and_antisymmetry(self, a, b):
        self.assertEqual(a.cmp(b), -b.cmp(a))
        relations = [a < b, a == b, a > b]
        self.assertEqual(sum(bool(r) for r in relations), 1)

    @FAST
    @given(_semver, _semver)
    def test_eq_implies_hash_eq(self, a, b):
        if a == b:
            self.assertEqual(hash(a), hash(b))

    @FAST
    @given(_semver, _semver, _semver)
    def test_transitivity(self, a, b, c):
        if a <= b and b <= c:
            self.assertLessEqual(a, c)


@requires_hypothesis
class TestConstraintProperties(unittest.TestCase):
    @FAST
    @given(_semver, _semver, st.sampled_from([">", ">=", "<", "<=", "==", "!="]))
    def test_operator_matches_cmp(self, a, b, op):
        expected = {
            ">": a.cmp(b) > 0,
            ">=": a.cmp(b) >= 0,
            "<": a.cmp(b) < 0,
            "<=": a.cmp(b) <= 0,
            "==": a.cmp(b) == 0,
            "!=": a.cmp(b) != 0,
        }[op]
        self.assertEqual(VersionConstraint(f"{op}{b}").satisfies(a), expected)

    @FAST
    @given(_semver)
    def test_wildcard_matches_everything(self, a):
        for expr in ("", "*", "latest"):
            self.assertTrue(VersionConstraint(expr).satisfies(a))

    @FAST
    @given(_semver, _semver)
    def test_conjunction_is_intersection(self, v, x):
        c = VersionConstraint(f">={v}, <={v}")
        self.assertEqual(c.satisfies(x), x == v)


VERSIONS = ["1.0.0", "1.1.0", "2.0.0"]
REQS = ["*", ">=1.0.0", "^1.0.0", ">=2.0.0", "<2.0.0"]


def _build_graph(seed: int, n: int, density: float):
    rng = random.Random(seed)
    names = [f"p{i}" for i in range(n)]
    table: dict[str, dict[str, dict]] = {}
    for i, name in enumerate(names):
        table[name] = {}
        for v in VERSIONS:
            deps = {names[j]: rng.choice(REQS)
                    for j in range(i + 1, n) if rng.random() < density}
            table[name][v] = {"kind": "lang", "dependencies": deps}
    return names, table


@requires_hypothesis
class TestSolverProperties(unittest.TestCase):
    @FAST
    @given(seed=st.integers(), n=st.integers(1, 6),
           density=st.floats(min_value=0.0, max_value=0.6))
    def test_any_plan_is_consistent_and_ordered(self, seed, n, density):
        names, table = _build_graph(seed, n, density)
        rng = random.Random(seed ^ 0x5EED)
        roots = [DependencySpec(name=names[0], requirement=rng.choice(REQS), kind="lang")]

        def lookup(name: str, kind: str):
            return table.get(name, {})

        try:
            result = solve(roots, lookup)
        except SolverError:
            return  # unsatisfiable for this graph is acceptable; nothing to check

        solved = {node.name: node for node in result.packages}

        # Every root requirement is satisfied by the chosen version.
        for r in roots:
            self.assertIn(r.name, solved)
            self.assertTrue(VersionConstraint(r.requirement).satisfies(
                solved[r.name].version))

        # Every declared dependency of every chosen version is present,
        # satisfies its constraint, and is ordered before its dependent.
        pos = {node.name: i for i, node in enumerate(result.packages)}
        for node in result.packages:
            meta = table[node.name][str(node.version)]
            for dep, req in meta.get("dependencies", {}).items():
                self.assertIn(dep, solved, f"{node.name} needs {dep}")
                self.assertTrue(
                    VersionConstraint(req).satisfies(solved[dep].version),
                    f"{dep}={solved[dep].version} must satisfy {req}")
                self.assertLess(pos[dep], pos[node.name],
                                f"{dep} must precede {node.name}")


@requires_hypothesis
class TestWorkspaceOrdering(unittest.TestCase):
    """Any acyclic member graph yields a topological order that places every
    dependency before its dependent, and cycles never cause a loop."""

    _NODES = ["m0", "m1", "m2", "m3", "m4"]
    _EDGES = [(j, i) for j in range(1, 5) for i in range(j)]

    @staticmethod
    def _materialize(root: Path, deps: dict[str, list[str]]) -> None:
        members = {n: {"path": n} for n in deps}
        (root / "novium.workspace.json").write_text(
            json.dumps({"workspace": "prop-ws", "members": members}),
            encoding="utf-8")
        for n, ds in deps.items():
            (root / n).mkdir()
            (root / n / "novium.json").write_text(json.dumps({
                "name": n, "version": "1.0.0", "edition": "2026",
                "kind": "lang", "description": "p", "license": "MIT",
                "dependencies": dict.fromkeys(ds, "*"),
            }), encoding="utf-8")

    @FAST
    @given(mask=st.lists(st.booleans(), min_size=10, max_size=10))
    def test_topo_order_places_dependencies_first(self, mask):
        from nupm.workspace import WorkspaceManager
        expected = {n: [] for n in self._NODES}
        for (j, i), keep in zip(self._EDGES, mask, strict=True):
            if keep:
                expected[self._NODES[j]].append(self._NODES[i])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._materialize(root, expected)
            ws = WorkspaceManager(root)
            graph = ws.member_graph()
            for n in self._NODES:
                self.assertEqual(graph[n], sorted(set(expected[n])))
            order = ws.topo_order()
            self.assertEqual(sorted(order), sorted(self._NODES))
            pos = {n: i for i, n in enumerate(order)}
            for n in self._NODES:
                for dep in expected[n]:
                    self.assertLess(pos[dep], pos[n])


if __name__ == "__main__":
    unittest.main()
