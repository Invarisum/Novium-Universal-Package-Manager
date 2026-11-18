"""Tests for host detection and platform-tag artifact selection (Pillar 4)."""
import os
import unittest
from unittest import mock

from nupm.platform_tag import (
    UNIVERSAL_TAG,
    _linux_tags,
    _macos_tags,
    _windows_tags,
    host_arch,
    host_os,
    host_platform,
    host_tags,
    linux_libc,
    macos_version,
    python_tag,
    select_artifact,
)


class TestHostIdentity(unittest.TestCase):
    def test_os_and_arch_are_populated(self):
        self.assertTrue(host_os())
        self.assertTrue(host_arch())
        self.assertIn("-", host_platform())

    def test_host_tags_always_include_universal(self):
        self.assertIn(UNIVERSAL_TAG, host_tags())

    def test_host_platform_includes_libc_on_linux(self):
        with mock.patch("nupm.platform_tag.host_os", return_value="linux"), \
                mock.patch("nupm.platform_tag.host_arch", return_value="x86_64"), \
                mock.patch("nupm.platform_tag.linux_libc", return_value="musl"):
            self.assertEqual(host_platform(), "linux-x86_64-musl")

    def test_python_tag_prefix(self):
        tag = python_tag()
        self.assertTrue(tag.startswith(("cp", "pp", "py")), tag)


class TestLibcAndMacos(unittest.TestCase):
    def test_libc_override(self):
        with mock.patch.dict(os.environ, {"NOVIUM_LIBC": "musl"}):
            self.assertEqual(linux_libc(), "musl")
        with mock.patch.dict(os.environ, {"NOVIUM_LIBC": "glibc"}):
            self.assertEqual(linux_libc(), "glibc")

    def test_macos_version_is_pair(self):
        version = macos_version()
        self.assertEqual(len(version), 2)
        self.assertTrue(all(isinstance(p, int) for p in version))


class TestTagExpansion(unittest.TestCase):
    def test_windows_tags(self):
        tags = _windows_tags("x86_64")
        self.assertEqual(tags, {"win_amd64"})
        self.assertNotIn("win32", tags)  # only claim the actual host architecture

    def test_linux_x86_64_tags(self):
        tags = _linux_tags("x86_64")
        self.assertIn("linux_x86_64", tags)
        self.assertIn("manylinux_2_17_x86_64", tags)
        self.assertIn("manylinux2014_x86_64", tags)
        self.assertIn("manylinux1_x86_64", tags)
        self.assertIn("musllinux_1_2_x86_64", tags)

    def test_linux_aarch64_tags(self):
        tags = _linux_tags("aarch64")
        self.assertIn("manylinux_2_28_aarch64", tags)
        self.assertIn("manylinux2014_aarch64", tags)

    def test_macos_arm64_tags(self):
        tags = _macos_tags("arm64")
        self.assertIn("macosx_11_0_arm64", tags)

    def test_macos_x86_64_tags(self):
        tags = _macos_tags("x86_64")
        self.assertIn("macosx_10_9_x86_64", tags)

    def test_musl_host_selects_musllinux_artifact(self):
        host = {"musllinux_1_2_x86_64", "any"}
        arts = [
            {"kind": "wheel", "platform": "musllinux_1_2_x86_64", "url": "musl.whl"},
            {"kind": "wheel", "platform": "manylinux_2_17_x86_64", "url": "glibc.whl"},
        ]
        match = select_artifact(arts, host=host)
        self.assertIsNotNone(match)
        self.assertEqual(match.artifact["url"], "musl.whl")


class TestArtifactSelection(unittest.TestCase):
    def setUp(self):
        self.host = {"win_amd64", "any"}

    def test_exact_binary_beats_universal(self):
        arts = [
            {"kind": "wheel", "platform": "any", "url": "pure.whl"},
            {"kind": "wheel", "platform": "win_amd64", "url": "win.whl"},
            {"kind": "sdist", "url": "src.tar.gz"},
        ]
        m = select_artifact(arts, host=self.host)
        self.assertIsNotNone(m)
        self.assertEqual(m.artifact["url"], "win.whl")
        self.assertFalse(m.source)

    def test_universal_used_when_no_platform_binary(self):
        arts = [
            {"kind": "wheel", "platform": "any", "url": "pure.whl"},
            {"kind": "sdist", "url": "src.tar.gz"},
        ]
        m = select_artifact(arts, host=self.host)
        self.assertEqual(m.artifact["url"], "pure.whl")

    def test_incompatible_platform_is_skipped(self):
        arts = [{"kind": "wheel", "platform": "manylinux_2_17_x86_64", "url": "linux.whl"}]
        self.assertIsNone(select_artifact(arts, host=self.host))

    def test_source_fallback_selected_last(self):
        arts = [{"kind": "sdist", "url": "src.tar.gz"}]
        m = select_artifact(arts, host=self.host, allow_source=True)
        self.assertIsNotNone(m)
        self.assertTrue(m.source)
        # ...but excluded entirely when source builds are disallowed.
        self.assertIsNone(select_artifact(arts, host=self.host, allow_source=False))

    def test_source_inferred_from_url_suffix(self):
        arts = [{"url": "pkg-1.0.tar.gz"}]
        m = select_artifact(arts, host=self.host, allow_source=True)
        self.assertTrue(m.source)

    def test_empty_artifacts(self):
        self.assertIsNone(select_artifact([], host=self.host))
        self.assertIsNone(select_artifact(None, host=self.host))


if __name__ == "__main__":
    unittest.main()
