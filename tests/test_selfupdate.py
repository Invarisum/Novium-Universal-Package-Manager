"""Tests for the hardened self-update trust gate (``nupm.selfupdate``)."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import selfupdate


def _registry(path: Path, packages: dict) -> Path:
    path.write_text(json.dumps({"packages": packages}), encoding="utf-8")
    return path


def _capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = fn()
    return rc, buf.getvalue()


class TestUsableRelease(unittest.TestCase):
    def test_accepts_well_formed_signed(self):
        self.assertTrue(selfupdate.usable_release("1.2.3", {"sha256": "a" * 64}))
        self.assertTrue(selfupdate.usable_release("v2.0", {"sha256": "b"}))

    def test_rejects_malformed_version(self):
        self.assertFalse(selfupdate.usable_release("not-a-version", {"sha256": "a"}))
        self.assertFalse(selfupdate.usable_release("1.2.3.4.5", {"sha256": "a"}))

    def test_rejects_missing_checksum(self):
        self.assertFalse(selfupdate.usable_release("1.2.3", {}))
        self.assertFalse(selfupdate.usable_release("1.2.3", "sha"))
        self.assertFalse(selfupdate.usable_release("1.2.3", {"sha256": "   "}))


class TestParseVersion(unittest.TestCase):
    def test_parses_leading_triple(self):
        self.assertEqual(selfupdate._parse_ver("1.4.2-rc1"), (1, 4, 2))
        self.assertEqual(selfupdate._parse_ver("2026"), (2026,))


class TestCheckSelfUpdate(unittest.TestCase):
    def test_offline_short_circuits(self):
        with mock.patch.dict(os.environ, {"NOVIUM_OFFLINE": "1"}):
            avail, cur, newest = selfupdate.check_self_update()
        self.assertFalse(avail)
        self.assertEqual(cur, newest)

    def test_newer_signed_release_detected(self):
        with tempfile.TemporaryDirectory() as td:
            reg = _registry(Path(td) / "registry.json", {
                "novium_upm": {
                    "0.0.1": {"sha256": "x"},
                    "9999.0.0": {"sha256": "y"},
                    "9999.0.1": {"sha256": ""},  # unsigned -> ignored
                },
            })
            avail, _cur, newest = selfupdate.check_self_update(reg.as_uri())
            self.assertTrue(avail)
            self.assertEqual(newest, "9999.0.0")

    def test_malformed_registry_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "registry.json"
            bad.write_text("{ not json", encoding="utf-8")
            avail, cur, newest = selfupdate.check_self_update(bad.as_uri())
            self.assertFalse(avail)
            self.assertEqual(cur, cur)
            self.assertEqual(newest, cur)


class TestMaybeSelfUpdate(unittest.TestCase):
    def test_disabled_by_env(self):
        with mock.patch.dict(os.environ, {"NOVIUM_NO_SELF_UPDATE": "1"}):
            rc, out = _capture(lambda: selfupdate.maybe_self_update())
        self.assertIsNone(rc)
        self.assertEqual(out, "")

    def test_prints_when_newer_available(self):
        with tempfile.TemporaryDirectory() as td:
            reg = _registry(Path(td) / "registry.json", {
                "nupm": {"9999.0.0": {"sha256": "z"}},
            })
            env = {k: v for k, v in os.environ.items()
                   if k not in ("NOVIUM_NO_SELF_UPDATE", "NOVIUM_OFFLINE")}
            env["NOVIUM_SELF_UPDATE_NOTICE"] = "1"
            with mock.patch.dict(os.environ, env, clear=True):
                _rc, out = _capture(
                    lambda: selfupdate.maybe_self_update(reg.as_uri()))
        self.assertIn("self-update", out)


    def test_notice_is_cached_between_checks(self):
        with tempfile.TemporaryDirectory() as td:
            env = {k: v for k, v in os.environ.items()
                   if k not in ("NOVIUM_NO_SELF_UPDATE", "NOVIUM_OFFLINE")}
            env["NOVIUM_CACHE_DIR"] = td
            env["NOVIUM_SELF_UPDATE_NOTICE"] = "1"
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch("nupm.selfupdate.check_self_update",
                            return_value=(True, "1.0.0", "2.0.0")) as check:
                _capture(lambda: selfupdate.maybe_self_update("mem://registry"))
                _capture(lambda: selfupdate.maybe_self_update("mem://registry"))
            self.assertEqual(check.call_count, 1)


class TestDoSelfUpdate(unittest.TestCase):
    def test_already_latest_offline(self):
        with mock.patch.dict(os.environ, {"NOVIUM_OFFLINE": "1"}):
            rc, out = _capture(lambda: selfupdate.do_self_update())
        self.assertEqual(rc, 0)
        self.assertIn("already latest", out)

    def test_successful_reinstall(self):
        with tempfile.TemporaryDirectory() as td:
            reg = _registry(Path(td) / "registry.json", {
                "novium_upm": {"9999.0.0": {"sha256": "z"}},
            })
            with mock.patch.dict(os.environ, {"NOVIUM_SELF_UPDATE_LOCAL": "1"}), \
                 mock.patch.object(selfupdate, "_release_entry", return_value={}), \
                 mock.patch.object(selfupdate.subprocess, "run",
                                   return_value=mock.Mock(returncode=0)):
                rc, out = _capture(
                    lambda: selfupdate.do_self_update(reg.as_uri()))
        self.assertEqual(rc, 0)
        self.assertIn("self-update ok", out)

    def test_failed_reinstall_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            reg = _registry(Path(td) / "registry.json", {
                "novium_upm": {"9999.0.0": {"sha256": "z"}},
            })
            with mock.patch.dict(os.environ, {"NOVIUM_SELF_UPDATE_LOCAL": "1"}), \
                 mock.patch.object(selfupdate, "_release_entry", return_value={}), \
                 mock.patch.object(selfupdate.subprocess, "run",
                                   side_effect=RuntimeError("boom")):
                rc, out = _capture(
                    lambda: selfupdate.do_self_update(reg.as_uri()))
        self.assertEqual(rc, 1)
        self.assertIn("reinstall failed", out)


    def test_verified_artifact_update(self):
        with tempfile.TemporaryDirectory() as td:
            artifact = Path(td) / "novium_upm-2.0.0-py3-none-any.whl"
            artifact.write_bytes(b"wheel")
            entry = {"url": "https://example.invalid/x.whl", "sha256": "a" * 64}
            with mock.patch.object(selfupdate, "check_self_update",
                                   return_value=(True, "1.0.0", "2.0.0")), \
                 mock.patch.object(selfupdate, "_release_entry", return_value=entry), \
                 mock.patch.object(selfupdate, "_download_verified",
                                   return_value=artifact), \
                 mock.patch.object(selfupdate, "_install_artifact", return_value=0) as install:
                rc, out = _capture(lambda: selfupdate.do_self_update("https://reg"))
        self.assertEqual(rc, 0)
        self.assertIn("self-update ok", out)
        install.assert_called_once()

    def test_verification_failure_aborts(self):
        entry = {"url": "https://example.invalid/x.whl", "sha256": "a" * 64}
        with mock.patch.object(selfupdate, "check_self_update",
                               return_value=(True, "1.0.0", "2.0.0")), \
             mock.patch.object(selfupdate, "_release_entry", return_value=entry), \
             mock.patch.object(selfupdate, "_download_verified",
                               side_effect=RuntimeError("bad signature")):
            rc, out = _capture(lambda: selfupdate.do_self_update("https://reg"))
        self.assertEqual(rc, 1)
        self.assertIn("verification failed", out)


if __name__ == "__main__":
    unittest.main()
