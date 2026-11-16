"""The generated Python ABI bridge must stay in sync with the C header."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nupm.bridge import abi_codes, c_abi  # noqa: E402


class TestAbiCodes(unittest.TestCase):
    def test_generator_is_in_sync(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "gen_c_abi.py"), "--check"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_codes_match_header(self):
        header = (ROOT / "nupm" / "bridge" / "novium_pkg_abi.h").read_text(encoding="utf-8")
        import re
        for name, value in re.findall(
            r"^\s*#define\s+(NOVIUM_PKG_[A-Z0-9_]+)\s+(-?\d+)\s*$",
            header, re.M,
        ):
            self.assertEqual(getattr(abi_codes, name), int(value))

    def test_bridge_reexports_generated_codes(self):
        self.assertEqual(c_abi.NOVIUM_PKG_OK, abi_codes.NOVIUM_PKG_OK)
        self.assertEqual(c_abi.NOVIUM_PKG_ERR_INVALID_ARG,
                         abi_codes.NOVIUM_PKG_ERR_INVALID_ARG)
        self.assertEqual(c_abi.ABI_FUNCTIONS, abi_codes.ABI_FUNCTIONS)
        self.assertEqual(len(c_abi.ABI_FUNCTIONS), 6)


if __name__ == "__main__":
    unittest.main()
