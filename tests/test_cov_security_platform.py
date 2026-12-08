"""Focused offline coverage tests for ``nupm.platform_tag`` and ``nupm.security``.

Every test is hermetic: no network, temporary directories for filesystem work,
and all patched globals/environments are restored by context managers.
"""
import hashlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from nupm import platform_tag as pt
from nupm import security as sec
from nupm.signing import generate_keypair, sign_bytes


class TestHostDetection(unittest.TestCase):
    def test_host_os_all_branches(self):
        cases = (
            ("win32", "windows"),
            ("win64", "windows"),
            ("darwin", "macos"),
            ("linux", "linux"),
            ("linux2", "linux"),
            ("freebsd13", "freebsd13"),
        )
        for value, expected in cases:
            with self.subTest(value=value), mock.patch.object(pt.sys, "platform", value):
                self.assertEqual(pt.host_os(), expected)

    def test_host_arch_aliases_and_unknown(self):
        cases = (
            ("AMD64", "x86_64"),
            ("x64", "x86_64"),
            ("aarch64", "arm64"),
            ("arm64", "arm64"),
            ("x86", "i686"),
            ("i386", "i686"),
            ("i486", "i686"),
            ("i586", "i686"),
            ("ppc64le", "ppc64le"),
            ("", "unknown"),
        )
        for machine, expected in cases:
            with self.subTest(machine=machine), \
                    mock.patch.object(pt._platform, "machine", return_value=machine):
                self.assertEqual(pt.host_arch(), expected)
        with mock.patch.object(pt._platform, "machine", return_value=None):
            self.assertEqual(pt.host_arch(), "unknown")

    def test_python_tag_all_implementations(self):
        vi = SimpleNamespace(major=3, minor=13)
        for impl, prefix in (("CPython", "cp"), ("PyPy", "pp"), ("Jython", "py")):
            with self.subTest(impl=impl), \
                    mock.patch.object(pt._platform, "python_implementation", return_value=impl), \
                    mock.patch.object(pt.sys, "version_info", vi):
                self.assertEqual(pt.python_tag(), f"{prefix}313")

    def test_python_abi_tag_override(self):
        for value in ("cp313-custom", "  MUSL "):
            with self.subTest(value=value), \
                    mock.patch.dict("os.environ", {"PYTHON_ABI_TAG": value}):
                self.assertEqual(pt.python_abi_tag(), value)
        with mock.patch.dict("os.environ", {"PYTHON_ABI_TAG": ""}):
            self.assertEqual(pt.python_abi_tag(), pt.python_tag())

    def test_python_abi_tag_default_prefix(self):
        vi = SimpleNamespace(major=3, minor=12)
        for impl, prefix in (("CPython", "cp"), ("PyPy", "pp"), ("Jython", "py")):
            with self.subTest(impl=impl), \
                    mock.patch.dict("os.environ", {"PYTHON_ABI_TAG": ""}), \
                    mock.patch.object(pt._platform, "python_implementation", return_value=impl), \
                    mock.patch.object(pt.sys, "version_info", vi):
                self.assertEqual(pt.python_abi_tag(), f"{prefix}312")

    def test_linux_libc_override_and_detection(self):
        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": "musl"}):
            self.assertEqual(pt.linux_libc(), "musl")
        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": "  GLIBC "}):
            self.assertEqual(pt.linux_libc(), "glibc")

        # An override not in the accepted set falls through to detection.
        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": "bionic"}), \
                mock.patch.object(pt, "host_os", return_value="windows"):
            self.assertEqual(pt.linux_libc(), "unknown")

        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": ""}), \
                mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt.os.path, "exists", return_value=True):
            self.assertEqual(pt.linux_libc(), "musl")

        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": ""}), \
                mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt.os.path, "exists", return_value=False), \
                mock.patch.object(pt._platform, "libc_ver", return_value=("musl", "1.2")):
            self.assertEqual(pt.linux_libc(), "musl")

        with mock.patch.dict("os.environ", {"NOVIUM_LIBC": ""}), \
                mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt.os.path, "exists", return_value=False), \
                mock.patch.object(pt._platform, "libc_ver", return_value=("glibc", "2.39")):
            self.assertEqual(pt.linux_libc(), "glibc")

    def test_macos_version_all_branches(self):
        cases = (
            (("14.5.1", "", ""), (14, 5)),   # break once two digits collected
            (("13", "", ""), (13, 0)),        # pad with zero
            (("", "", ""), (0, 0)),           # nothing digit-like
            (("1x.2y.3z", "", ""), (0, 0)),   # skip non-digit parts
        )
        for release, expected in cases:
            with self.subTest(release=release), \
                    mock.patch.object(pt._platform, "mac_ver", return_value=release):
                self.assertEqual(pt.macos_version(), expected)

    def test_host_platform_branches(self):
        with mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt, "host_arch", return_value="arm64"), \
                mock.patch.object(pt, "linux_libc", return_value="musl"):
            self.assertEqual(pt.host_platform(), "linux-arm64-musl")
        with mock.patch.object(pt, "host_os", return_value="macos"), \
                mock.patch.object(pt, "host_arch", return_value="arm64"):
            self.assertEqual(pt.host_platform(), "macos-arm64")

    def test_host_identity_is_complete(self):
        with mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt, "host_arch", return_value="x86_64"), \
                mock.patch.object(pt, "host_platform", return_value="linux-x86_64-glibc"), \
                mock.patch.object(pt, "python_tag", return_value="cp313"), \
                mock.patch.object(pt, "host_tags", return_value=["linux_x86_64", "any"]):
            ident = pt.host_identity()
        self.assertEqual(ident, {
            "os": "linux",
            "arch": "x86_64",
            "platform": "linux-x86_64-glibc",
            "python": "cp313",
            "tags": ["any", "linux_x86_64"],
        })


class TestTagExpansion(unittest.TestCase):
    def test_windows_tags_unknown_arch(self):
        tags = pt._windows_tags("riscv64")
        self.assertEqual(tags, {"win_riscv64"})
        self.assertNotIn("win32", tags)  # must not claim other architectures

    def test_arm64_linux_emits_aarch64_wheel_tags(self):
        with mock.patch.object(pt, "host_os", return_value="linux"), \
             mock.patch.object(pt, "host_arch", return_value="arm64"):
            tags = pt.host_tags()
        self.assertIn("linux_arm64", tags)
        self.assertIn("manylinux_2_17_aarch64", tags)
        self.assertIn("manylinux2014_aarch64", tags)

    def test_macos_tags_versioned_and_unknown_host(self):
        with mock.patch.object(pt, "macos_version", return_value=(14, 5)):
            tags = pt._macos_tags("arm64")
        self.assertIn("macosx_14_5_arm64", tags)
        self.assertIn("macosx_11_0_arm64", tags)

        with mock.patch.object(pt, "macos_version", return_value=(0, 0)):
            tags = pt._macos_tags("x86_64")
        self.assertIn("macosx_10_9_x86_64", tags)
        self.assertTrue(all(not t.startswith("macosx_0_") for t in tags))

    def test_linux_tags_arch_branches(self):
        x86 = pt._linux_tags("x86_64")
        self.assertIn("manylinux1_x86_64", x86)
        self.assertIn("manylinux2010_x86_64", x86)
        self.assertIn("manylinux2014_x86_64", x86)

        aarch64 = pt._linux_tags("aarch64")
        self.assertNotIn("manylinux1_aarch64", aarch64)
        self.assertIn("manylinux2010_aarch64", aarch64)
        self.assertIn("manylinux2014_aarch64", aarch64)

        other = pt._linux_tags("riscv64")
        self.assertNotIn("manylinux1_riscv64", other)
        self.assertNotIn("manylinux2014_riscv64", other)
        self.assertIn("linux_riscv64", other)
        self.assertIn("musllinux_1_2_riscv64", other)

    def test_host_tags_dispatches_on_os(self):
        with mock.patch.object(pt, "host_os", return_value="windows"), \
                mock.patch.object(pt, "host_arch", return_value="x86_64"):
            self.assertIn("win_amd64", pt.host_tags())

        with mock.patch.object(pt, "host_os", return_value="macos"), \
                mock.patch.object(pt, "host_arch", return_value="arm64"), \
                mock.patch.object(pt, "macos_version", return_value=(14, 0)):
            self.assertIn("macosx_11_0_arm64", pt.host_tags())

        with mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt, "host_arch", return_value="x86_64"):
            self.assertIn("manylinux_2_17_x86_64", pt.host_tags())

        with mock.patch.object(pt, "host_os", return_value="freebsd"), \
                mock.patch.object(pt, "host_arch", return_value="amd64"):
            self.assertEqual(pt.host_tags(), {"any"})


class TestArtifactMatching(unittest.TestCase):
    def test_kind_of_all_branches(self):
        self.assertEqual(pt._kind_of({"kind": "WHEEL", "url": "x.whl"}), pt.WHEEL)
        self.assertEqual(pt._kind_of({"url": "pkg-1.0.tar.gz"}), pt.SDIST)
        for suffix in (".tgz", ".tar.bz2", ".tar.xz", ".zip.src", ".src.tar.gz"):
            with self.subTest(suffix=suffix):
                self.assertEqual(pt._kind_of({"url": "pkg" + suffix}), pt.SDIST)
        self.assertEqual(pt._kind_of({"url": "pkg.whl"}), pt.BINARY)

    def test_artifact_tags_all_branches(self):
        self.assertEqual(pt._artifact_tags({}), set())
        self.assertEqual(pt._artifact_tags({"platform": 123, "tags": None}), set())
        self.assertEqual(
            pt._artifact_tags({"platform": "WIN_AMD64",
                               "tags": ["Any", "", 5, "LINUX_X86_64"]}),
            {"win_amd64", "any", "linux_x86_64"},
        )

    def test_match_sdist(self):
        match = pt.match_artifact({"kind": "sdist", "url": "x.tar.gz"}, {"any"})
        self.assertIsNotNone(match)
        self.assertTrue(match.source)
        self.assertEqual(match.score, pt._KIND_RANK[pt.SDIST] + 1)
        self.assertIn("source distribution", match.reason)

    def test_match_no_shared_tag(self):
        art = {"kind": "binary", "platform": "solaris"}
        self.assertIsNone(pt.match_artifact(art, {"any", "win_amd64"}))

    def test_match_interpreter_mismatch(self):
        art = {"kind": "wheel", "platform": "win_amd64", "python": "py99"}
        match = pt.match_artifact(art, {"win_amd64", "any"})
        self.assertIsNotNone(match)
        self.assertEqual(match.score, pt._KIND_RANK[pt.WHEEL] - 20)
        self.assertIn("interpreter mismatch", match.reason)
        self.assertFalse(match.source)

    def test_match_python_tag_variants_are_accepted(self):
        vi = sys.version_info
        values = ("cp999", f"py{vi.major}", f"py{vi.major}{vi.minor}", "py3", "py2.py3", "")
        with mock.patch.object(pt, "python_tag", return_value="cp999"):
            for value in values:
                with self.subTest(value=value):
                    art = {"kind": "wheel", "platform": "any", "python": value}
                    self.assertIsNotNone(pt.match_artifact(art, {"any"}))

    def test_match_universal_artifact(self):
        match = pt.match_artifact({"kind": "wheel", "platform": "any"}, {"any"})
        self.assertEqual(match.score, pt._KIND_RANK[pt.WHEEL] + 10)
        self.assertEqual(match.reason, "universal artifact")

    def test_match_platform_match_with_multiple_tags(self):
        art = {"kind": "binary", "tags": ["win_amd64", "linux_x86_64"]}
        match = pt.match_artifact(art, {"win_amd64", "any"})
        self.assertEqual(match.score, pt._KIND_RANK[pt.BINARY] + 100)
        self.assertIn("platform match", match.reason)

    def test_match_coarse_os_arch_exact(self):
        art = {"kind": "binary", "url": "x.bin", "os": "WINDOWS", "arch": "X86_64"}
        with mock.patch.object(pt, "host_os", return_value="windows"), \
                mock.patch.object(pt, "host_arch", return_value="x86_64"):
            match = pt.match_artifact(art, {"any"})
        self.assertIsNotNone(match)
        # coarse exact match adds "any" plus "windows-x86_64" (two tags).
        self.assertEqual(match.score, pt._KIND_RANK[pt.BINARY] + 100)

    def test_match_coarse_os_arch_mismatch(self):
        art = {"kind": "binary", "url": "x.bin", "os": "windows", "arch": "x86_64"}
        with mock.patch.object(pt, "host_os", return_value="linux"), \
                mock.patch.object(pt, "host_arch", return_value="arm64"):
            match = pt.match_artifact(art, {"windows-x86_64", "any"})
        self.assertIsNotNone(match)
        self.assertEqual(match.score, pt._KIND_RANK[pt.BINARY] + 100)


class TestArtifactSelection(unittest.TestCase):
    def test_select_empty(self):
        self.assertIsNone(pt.select_artifact([], host={"any"}))
        self.assertIsNone(pt.select_artifact(None, host={"any"}))

    def test_select_uses_default_host_when_none(self):
        with mock.patch.object(pt, "host_tags", return_value={"any", "win_amd64"}):
            match = pt.select_artifact([{"kind": "wheel", "platform": "win_amd64"}])
        self.assertIsNotNone(match)
        self.assertEqual(match.artifact["platform"], "win_amd64")

    def test_select_skips_non_dicts_no_matches_and_lower_scores(self):
        arts = [
            "not a dict",
            None,
            42,
            {"kind": "wheel", "platform": "solaris"},      # no match
            {"kind": "binary", "platform": "win_amd64"},   # best
            {"kind": "wheel", "platform": "any"},          # lower score
            {"kind": "sdist", "url": "src.tar.gz"},        # lower score
        ]
        match = pt.select_artifact(arts, host={"win_amd64", "any"})
        self.assertIsNotNone(match)
        self.assertEqual(match.artifact["platform"], "win_amd64")

    def test_select_excludes_source_when_disallowed(self):
        arts = [{"kind": "sdist", "url": "src.tar.gz"},
                {"kind": "binary", "platform": "any"}]
        match = pt.select_artifact(arts, host={"any"}, allow_source=False)
        self.assertIsNotNone(match)
        self.assertEqual(match.artifact["kind"], "binary")


def _make_zip(entries):
    """Build an in-memory ZIP from ``(name, bytes)`` pairs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries:
            # zipfile on Python 3.10 indexes filename[-1] for plain string
            # names, which blows up on the empty member name we test for.
            entry = name
            if not entry:
                entry = zipfile.ZipInfo(name)
            zf.writestr(entry, data)
    return buf.getvalue()


class TestSafeJoin(unittest.TestCase):
    def test_normalizes_separators_and_leading_slash(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            joined = sec.safe_join(base, "sub\\dir", "/file.txt")
            self.assertTrue(joined.is_relative_to(base.resolve()))
            self.assertEqual(joined.name, "file.txt")
            # A single-character part and a plain path are also allowed.
            self.assertEqual(sec.safe_join(base, "a", "b").name, "b")

    def test_drive_letters_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            for bad in ("C:/evil", "D:evil", "z:\\foo"):
                with self.subTest(bad=bad), self.assertRaises(sec.SecurityError):
                    sec.safe_join(Path(td), bad)

    def test_nul_byte_rejected(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(sec.SecurityError):
            sec.safe_join(Path(td), "bad\x00name")

    def test_traversal_outside_base_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            for parts in (("..", "outside"), ("a/../../outside",)):
                with self.subTest(parts=parts), self.assertRaises(sec.SecurityError):
                    sec.safe_join(Path(td), *parts)


class TestSafeExtract(unittest.TestCase):
    def test_valid_archive_extracts_files_and_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "dest"
            data = _make_zip([("dir/", b""), ("dir/file.txt", b"hello")])
            extracted = sec.safe_extract(data, dest)
            self.assertIn("file.txt", [p.name for p in extracted])
            self.assertTrue((dest / "dir").is_dir())
            self.assertEqual((dest / "dir" / "file.txt").read_bytes(), b"hello")

    def test_empty_member_skips_write_loop(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "dest"
            extracted = sec.safe_extract(_make_zip([("empty.txt", b"")]), dest)
            self.assertEqual(len(extracted), 1)
            self.assertEqual((dest / "empty.txt").read_bytes(), b"")

    def test_too_many_members(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_zip([("a.txt", b"1"), ("b.txt", b"2")])
            with self.assertRaises(sec.SecurityError):
                sec.safe_extract(data, Path(td) / "d", max_files=1)

    def test_symlink_member_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            info = zipfile.ZipInfo("link")
            info.external_attr = 0o120777 << 16
            zf.writestr(info, b"../../etc/passwd")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(sec.SecurityError) as ctx:
                sec.safe_extract(buf.getvalue(), Path(td) / "d")
            self.assertIn("Symlink", str(ctx.exception))

    def test_member_over_size_cap(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_zip([("big.bin", b"x" * 100)])
            with self.assertRaises(sec.SecurityError) as ctx:
                sec.safe_extract(data, Path(td) / "d", max_file_bytes=10)
            self.assertIn("over the 10 cap", str(ctx.exception))

    def test_total_decompressed_over_cap(self):
        with tempfile.TemporaryDirectory() as td:
            data = _make_zip([("a.bin", b"x" * 6), ("b.bin", b"y" * 6)])
            with self.assertRaises(sec.SecurityError) as ctx:
                sec.safe_extract(data, Path(td) / "d",
                                 max_file_bytes=100, max_total_bytes=10)
            self.assertIn("decompresses past", str(ctx.exception))

    def test_absolute_and_drive_letter_members_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            for name in ("/abs.txt", "C:/evil.txt", ""):
                with self.subTest(name=name), self.assertRaises(sec.SecurityError) as ctx:
                    sec.safe_extract(_make_zip([(name, b"x")]), Path(td) / "d")
                self.assertIn("Absolute path", str(ctx.exception))

    def test_invalid_zip_raises_security_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(sec.SecurityError) as ctx:
                sec.safe_extract(b"this is not a zip archive", Path(td) / "d")
            self.assertIn("Invalid ZIP archive", str(ctx.exception))


class TestHashingAndChecksums(unittest.TestCase):
    def test_hash_helpers(self):
        self.assertEqual(sec.hash_bytes(b"abc"), hashlib.sha256(b"abc").hexdigest())
        self.assertEqual(sec.hash_bytes(b"abc", "md5"), hashlib.md5(b"abc").hexdigest())
        with tempfile.TemporaryDirectory() as td:
            full = Path(td) / "full.bin"
            full.write_bytes(b"abc")
            self.assertEqual(sec.hash_file(full), hashlib.sha256(b"abc").hexdigest())
            empty = Path(td) / "empty.bin"
            empty.write_bytes(b"")
            self.assertEqual(sec.hash_file(empty), hashlib.sha256(b"").hexdigest())

    def test_verify_checksum_normalizes_and_rejects(self):
        digest = sec.hash_bytes(b"data")
        self.assertTrue(sec.verify_checksum(b"data", "  " + digest.upper() + " "))
        with self.assertRaises(sec.SecurityError):
            sec.verify_checksum(b"data", "0" * 64)


class TestSignatureVerification(unittest.TestCase):
    def test_requires_crypto_package(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "f.bin"
            path.write_bytes(b"payload")
            with mock.patch.object(sec, "crypto_available", return_value=False), \
                    self.assertRaises(sec.SecurityError) as ctx:
                sec.verify_signature_file(path, "sig", "pub")
            self.assertIn("cryptography", str(ctx.exception))

    def test_bad_base64_returns_false(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "f.bin"
            path.write_bytes(b"payload")
            self.assertFalse(sec.verify_signature_file(path, "sig", "!!!not-base64!!!"))

    def test_valid_and_invalid_signatures(self):
        payload = b"multi-gig model checkpoint (pretend)"
        keys = generate_keypair()
        signature = sign_bytes(payload, keys.private_key)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "model.bin"
            path.write_bytes(payload)
            self.assertTrue(sec.verify_signature_file(path, signature, keys.public_key))

            wrong = sign_bytes(b"different payload", keys.private_key)
            self.assertFalse(sec.verify_signature_file(path, wrong, keys.public_key))

            # Missing file surfaces as OSError, which is also swallowed to False.
            self.assertFalse(sec.verify_signature_file(
                Path(td) / "missing.bin", signature, keys.public_key))

    def test_empty_payload_signature(self):
        """An Ed25519 signature over an empty file must verify (no mmap)."""
        keys = generate_keypair()
        signature = sign_bytes(b"", keys.private_key)
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.bin"
            empty.write_bytes(b"")
            self.assertTrue(sec.verify_signature_file(empty, signature, keys.public_key))

    def test_import_error_fallback_isolated(self):
        """Exercise the standalone-import fallback without reloading the shared module.

        importlib.reload() would replace module-level exception classes (e.g.
        SecurityError) and break other test modules holding references to them.
        """
        source = Path(sec.__file__).read_text(encoding="utf-8")
        namespace = {"__name__": "nupm._security_standalone_probe",
                     "__file__": sec.__file__}
        with mock.patch.dict(sys.modules, {"nupm.signing": None}):
            exec(compile(source, sec.__file__, "exec"), namespace)
        self.assertFalse(namespace["crypto_available"]())
        self.assertFalse(namespace["verify_bytes"](b"data", b"sig", b"pub"))


if __name__ == "__main__":
    unittest.main()
