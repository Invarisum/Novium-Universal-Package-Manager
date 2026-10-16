"""Tests for host detection and platform-tag artifact selection (Pillar 4)."""
import unittest

from nupm.platform_tag import (
    UNIVERSAL_TAG,
    host_arch,
    host_os,
    host_platform,
    host_tags,
    select_artifact,
)


class TestHostIdentity(unittest.TestCase):
    def test_os_and_arch_are_populated(self):
        self.assertTrue(host_os())
        self.assertTrue(host_arch())
        self.assertIn("-", host_platform())

    def test_host_tags_always_include_universal(self):
        self.assertIn(UNIVERSAL_TAG, host_tags())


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
