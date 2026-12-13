"""Strict, hashable SemVer and fail-loud constraints (P0 hardening).

Includes randomized (seeded, dependency-free) property checks for the ordering
invariants the resolver relies on: totality, antisymmetry, transitivity and the
eq/hash contract.
"""
import random
import unittest

from nupm.manifest import ManifestError, SemVer, VersionConstraint


def _random_semver(rng: random.Random) -> SemVer:
    pre_ids = []
    for _ in range(rng.randint(0, 3)):
        if rng.random() < 0.5:
            pre_ids.append(str(rng.randint(0, 30)))
        else:
            pre_ids.append(rng.choice(["alpha", "beta", "rc", "dev"]))
    return SemVer(
        major=rng.randint(0, 5),
        minor=rng.randint(0, 9),
        patch=rng.randint(0, 20),
        prerelease=".".join(pre_ids),
    )


class TestSemVerParsing(unittest.TestCase):
    def test_numeric_roundtrip(self):
        for s in ("1.2.3", "0.0.1", "10.20.30", "1.0.0-alpha.1", "2.0.0-rc.1"):
            self.assertEqual(str(SemVer.parse(s)), s)

    def test_v_prefix_and_lenient_field_count(self):
        self.assertEqual(SemVer.parse("v1.2.3"), SemVer(1, 2, 3))
        self.assertEqual(SemVer.parse("1.2"), SemVer(1, 2, 0))
        self.assertEqual(SemVer.parse("1"), SemVer(1, 0, 0))

    def test_pep440_prerelease_forms_parse_and_normalize(self):
        # PEP 440 style (no dash) is what PyPI/registries emit: 1.4.0rc25.
        cases = {
            "1.4.0rc25": "1.4.0-rc.25",
            "1.4.0b1": "1.4.0-b.1",
            "1.4.0a2": "1.4.0-a.2",
            "2.0beta3": "2.0.0-beta.3",
            "1.0.dev1": "1.0.0-dev.1",
        }
        for given, canonical in cases.items():
            self.assertEqual(str(SemVer.parse(given)), canonical, msg=given)
        # Normalization makes PEP 440 and dashed forms compare equal.
        self.assertEqual(SemVer.parse("1.4.0rc25"), SemVer.parse("1.4.0-rc.25"))
        self.assertLess(SemVer.parse("1.4.0rc9"), SemVer.parse("1.4.0rc10"))
        self.assertLess(SemVer.parse("1.4.0b1"), SemVer.parse("1.4.0rc1"))
        self.assertLess(SemVer.parse("1.4.0rc25"), SemVer.parse("1.4.0"))

    def test_stack_tag_is_opaque_prerelease(self):
        v = SemVer.parse("M4V1")
        self.assertEqual((v.major, v.minor, v.patch), (0, 0, 0))
        self.assertEqual(v.prerelease, "M4V1")

    def test_invalid_raises_and_try_parse_returns_none(self):
        for bad in ("not-a-version", "1.2.3.4.5", "", "1.2.x", ">=1.0.0"):
            with self.assertRaises(ManifestError, msg=bad):
                SemVer.parse(bad)
            self.assertIsNone(SemVer.try_parse(bad))


class TestSemVerPrecedence(unittest.TestCase):
    def test_canonical_prerelease_chain(self):
        chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta",
                 "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11",
                 "1.0.0-rc.1", "1.0.0"]
        parsed = [SemVer.parse(s) for s in chain]
        for i in range(len(parsed) - 1):
            self.assertLess(parsed[i], parsed[i + 1],
                            f"{chain[i]} should precede {chain[i + 1]}")

    def test_numeric_identifiers_compare_numerically(self):
        self.assertLess(SemVer.parse("1.0.0-9"), SemVer.parse("1.0.0-10"))

    def test_prerelease_precedes_release(self):
        self.assertLess(SemVer.parse("1.0.0-rc.9"), SemVer.parse("1.0.0"))

    def test_hashable_and_dict_keys(self):
        self.assertEqual(len({SemVer(1, 0, 0), SemVer(1, 0, 0)}), 1)
        keyed = {SemVer.parse("1.2.3"): "x"}
        self.assertEqual(keyed[SemVer(1, 2, 3)], "x")


class TestSemVerOrderProperties(unittest.TestCase):
    def test_randomized_order_invariants(self):
        rng = random.Random(20261016)
        versions = [_random_semver(rng) for _ in range(300)]
        for a in versions:
            self.assertEqual(a.cmp(a), 0)               # reflexive
            self.assertEqual(a, a)
            self.assertEqual(hash(a), hash(a))
            for b in rng.sample(versions, 25):
                self.assertEqual(a.cmp(b), -b.cmp(a))   # antisymmetric
                # totality: exactly one of <, ==, >
                rel = [a < b, a == b, a > b]
                self.assertEqual(sum(bool(x) for x in rel), 1)
                # eq/hash contract
                if a == b:
                    self.assertEqual(hash(a), hash(b))

    def test_randomized_transitivity(self):
        rng = random.Random(7)
        versions = [_random_semver(rng) for _ in range(120)]
        for _ in range(2000):
            a, b, c = (rng.choice(versions) for _ in range(3))
            if a <= b and b <= c:
                self.assertLessEqual(a, c)


class TestConstraintLoudness(unittest.TestCase):
    def test_space_separated_conjunction_is_rejected(self):
        # Previously over-matched everything (a silent false positive).
        with self.assertRaises(ManifestError):
            VersionConstraint(">=1.0.0 <2.0.0")

    def test_valid_forms_accepted(self):
        VersionConstraint(">=1.0.0, <2.0.0")
        VersionConstraint(">=1.0.0 && <2.0.0")
        VersionConstraint("^1.0.0 || ^2.0.0")
        VersionConstraint(">= 1.0.0")
        VersionConstraint("*")
        VersionConstraint("latest")
        VersionConstraint("")

    def test_garbage_atom_is_rejected(self):
        for bad in ("abc", ">=x", "~", "^^1.0.0", "||"):
            with self.assertRaises(ManifestError, msg=bad):
                VersionConstraint(bad)

    def test_conjunction_does_not_over_match(self):
        c = VersionConstraint(">=1.0.0, <2.0.0")
        self.assertFalse(c.satisfies(SemVer.parse("99.0.0")))
        self.assertTrue(c.satisfies(SemVer.parse("1.5.0")))

    def test_caret_and_tilde_zero_major(self):
        self.assertTrue(VersionConstraint("^0.2.0").satisfies(SemVer.parse("0.2.9")))
        self.assertFalse(VersionConstraint("^0.2.0").satisfies(SemVer.parse("0.3.0")))


if __name__ == "__main__":
    unittest.main()
