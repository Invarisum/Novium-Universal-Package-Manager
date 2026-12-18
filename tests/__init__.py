"""NUPM test package.

The canonical unittest entry point (`python -m unittest discover -s tests`)
delegates to the pytest suite, so there is exactly one source of truth for
what passes. Everything the pytest run uses (conftest fixtures, the hermetic
registry, coverage plugins) applies identically here.
"""
from __future__ import annotations

import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_IGNORED = ("test_installers.py", "test_e2e.py")


def load_tests(loader, tests, pattern):  # noqa: ARG001
    """Run the full pytest suite as a single unittest case."""
    import pytest

    class _PytestSuite(unittest.TestCase):
        def test_full_pytest_suite(self) -> None:
            argv = ["-q", "--tb=short", "-p", "no:cacheprovider",
                    f"--rootdir={_TESTS_DIR.parent}"]
            for name in _IGNORED:
                argv.append(f"--ignore={_TESTS_DIR / name}")
            rc = pytest.main(argv)
            self.assertEqual(rc, 0, "pytest suite failed")

    suite = unittest.TestSuite()
    suite.addTest(_PytestSuite("test_full_pytest_suite"))
    return suite
