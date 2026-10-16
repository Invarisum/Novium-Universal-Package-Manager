import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from nupm.security import SecurityError, hash_bytes, safe_extract, safe_join, verify_checksum


class TestSecurity(unittest.TestCase):
    def test_safe_join_valid(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            j = safe_join(base, "sub", "file.txt")
            self.assertTrue(j.is_relative_to(base.resolve()))
            self.assertEqual(j.name, "file.txt")

    def test_safe_join_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            with self.assertRaises(SecurityError):
                safe_join(base, "..", "escaped.txt")

            with self.assertRaises(SecurityError):
                safe_join(base, "a/../../escaped.txt")

    def test_safe_extract_zipslip_prevention(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "dest"
            dest.mkdir()

            # Create malicious zip with zipslip entry
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("ok.txt", "harmless content")
                zf.writestr("../../pwned.txt", "malicious payload")
            buf.seek(0)

            with self.assertRaises(SecurityError):
                safe_extract(buf.read(), dest)

            # Ensure malicious payload never escaped to parent dir
            self.assertFalse((Path(td) / "pwned.txt").exists())

    def test_checksum_verification(self):
        data = b"Novium Runtime ABI 1.0.0"
        h = hash_bytes(data)
        self.assertTrue(verify_checksum(data, h))

        with self.assertRaises(SecurityError):
            verify_checksum(data, "0000000000000000000000000000000000000000000000000000000000000000")


if __name__ == "__main__":
    unittest.main()
