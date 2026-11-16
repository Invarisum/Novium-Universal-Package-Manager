"""Tests for nupm.suggestions: fuzzy correction of mistyped package names."""

import unittest

from nupm.suggestions import candidate_names, prompt_install_correction, suggest_corrections


class TestSuggestions(unittest.TestCase):
    def setUp(self):
        self.registry = {
            "lang:math": {"1.0.0": {}},
            "math": {"1.0.0": {}},  # plain bucket for the same package
            "physics": {"2.0.0": {}},
            "numpy": {"1.24.0": {}},
        }

    def test_candidate_names_strip_kind_and_dedup(self):
        names = candidate_names(self.registry)
        self.assertEqual(names, ["math", "physics", "numpy"])

    def test_empty_registry(self):
        self.assertEqual(candidate_names({}), [])
        self.assertEqual(suggest_corrections("math", []), [])

    def test_exact_match_returns_itself(self):
        self.assertEqual(suggest_corrections("math", candidate_names(self.registry)),
                         ["math"])

    def test_close_match_for_typo(self):
        hits = suggest_corrections("maths", candidate_names(self.registry))
        self.assertIn("math", hits)

    def test_no_close_match(self):
        self.assertEqual(suggest_corrections("zzznotapkg", candidate_names(self.registry)), [])

    def test_cutoff_ignores_far_names(self):
        self.assertEqual(suggest_corrections("qwerty", candidate_names(self.registry)), [])

    def test_prompt_auto_install_returns_best_match(self):
        result = prompt_install_correction("maths", ["math", "physics"],
                                           auto_install=True)
        self.assertEqual(result, "math")

    def test_prompt_no_suggestions_returns_none(self):
        self.assertIsNone(prompt_install_correction("nope", []))


if __name__ == "__main__":
    unittest.main()
