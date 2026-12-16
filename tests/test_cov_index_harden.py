"""Focused offline coverage tests for indexes, harden, registry and suggestions.

Every test is fully offline: it uses temp directories, mocks, or stdlib HTTP
servers bound to 127.0.0.1. All patched globals are restored by context
managers so the rest of the suite is unaffected.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from nupm import harden as harden_mod
from nupm import indexes as idx
from nupm import registry as reg
from nupm import suggestions as sug
from nupm.manifest import NoviumManifest


# ---------------------------------------------------------------------------
# indexes.py
# ---------------------------------------------------------------------------
class TestIndexConstraintEdges(unittest.TestCase):
    def test_sanitize_constraint_skips_empty_atoms(self):
        self.assertEqual(idx.sanitize_constraint(">=1.0,,"), ">=1.0")
        self.assertEqual(idx.sanitize_constraint("~=1.0,,,"), "~1.0")

    def test_crate_atom_empty_and_arbitrary_equality(self):
        self.assertEqual(idx._crate_atom(""), "*")
        self.assertEqual(idx._crate_atom("*"), "*")
        self.assertEqual(idx.sanitize_crate_constraint("==1.2.3"), "=1.2.3")


class TestMarkerParserEdges(unittest.TestCase):
    def test_unparseable_markers_keep_dependency(self):
        # Unterminated quote -> _tokenize_marker returns None.
        self.assertTrue(idx._marker_applies('sys_platform == "unterminated'))
        # A character matched by no token rule also returns None.
        self.assertTrue(idx._marker_applies("python_version >= $3"))

    def test_and3_false_branch(self):
        self.assertFalse(idx._marker_applies(
            'python_version >= "3" and sys_platform == "fictional-os"'))

    def test_compare_version_operators(self):
        self.assertTrue(idx._compare("<", "1.0.0", "2.0.0"))
        self.assertTrue(idx._compare("<=", "1.0.0", "1.0.0"))
        self.assertTrue(idx._compare(">", "2.0.0", "1.0.0"))
        self.assertTrue(idx._compare("~=", "3.13.0", "3.12.0"))
        self.assertFalse(idx._compare("~=", "2.0.0", "3.0.0"))

    def test_compare_lexicographic_fallback_and_unknown_op(self):
        self.assertTrue(idx._compare("<", "apple", "banana"))
        self.assertTrue(idx._compare("<=", "a", "a"))
        self.assertTrue(idx._compare(">", "b", "a"))
        self.assertTrue(idx._compare(">=", "b", "a"))
        self.assertIsNone(idx._compare("??", "a", "b"))
        # Both operands parse as versions, but the operator is unknown: falls
        # past the ~= branch (235->237) and returns None.
        self.assertIsNone(idx._compare("??", "1.0.0", "2.0.0"))

    def test_compare_arbitrary_equality_and_in_with_none(self):
        self.assertTrue(idx._compare("===", "x", "x"))
        self.assertIsNone(idx._compare("in", None, "abc"))

    def test_parenthesized_and_unbalanced_markers(self):
        self.assertTrue(idx._marker_applies(
            '(python_version >= "3") and (sys_platform != "fictional-os")'))
        # Unbalanced parenthesis makes the parse fail (but keeps the dep).
        self.assertTrue(idx._marker_applies('(python_version >= "3"'))

    def test_not_in_and_dangling_not(self):
        # ``in`` is a substring test, so use the running interpreter's version
        # instead of hardcoding one (the suite runs on 3.10-3.13).
        current = f"{sys.version_info.major}.{sys.version_info.minor}"
        self.assertFalse(idx._marker_applies(f'python_version not in "{current}"'))
        self.assertTrue(idx._marker_applies('python_version not in "0.0"'))
        self.assertTrue(idx._marker_applies('python_version not == "3"'))

    def test_operand_keywords_and_non_operands(self):
        self.assertIsNone(idx._MarkerParser([("ident", "and")], {})._operand())
        self.assertIsNone(idx._MarkerParser([("op", "==")], {})._operand())

    def test_requirement_without_a_name(self):
        self.assertIsNone(idx._parse_requirement("-bad>=1"))
        self.assertIsNone(idx._parse_requirement("; only a marker"))


class TestPyPIIndexEdges(unittest.TestCase):
    def test_index_falls_back_to_latest_without_releases(self):
        doc = {
            "info": {"version": "2.0.0", "summary": "demo"},
            "urls": [{"filename": "d-2.0.0.tar.gz", "url": "https://f/d.tar.gz",
                      "digests": {"sha256": "a" * 64}}],
        }
        with mock.patch.object(idx, "_fetch_json", return_value=doc):
            out = idx.PyPIIndex("http://mirror/pypi").index("d")
        self.assertEqual(set(out), {"2.0.0"})
        self.assertEqual(out["2.0.0"]["kind"], "python")

    def test_translate_specific_version_never_uses_latest_urls(self):
        doc = {
            "info": {"version": "2.0.0"},
            "urls": [{"filename": "d-2.0.0.tar.gz", "url": "https://f/d.tar.gz",
                      "digests": {"sha256": "a" * 64}}],
            "releases": {},
        }
        entry = idx.PyPIIndex.translate(doc, "9.9.9")
        self.assertEqual(entry["version"], "9.9.9")
        self.assertEqual(entry["source"], "")
        self.assertEqual(entry["artifacts"], [])

    def test_translate_skips_yanked_non_dict_and_urlless_files(self):
        doc = {
            "info": {"version": "1.0"},
            "urls": [
                "not-a-dict",
                {"filename": "d-1.0.tar.gz", "url": "https://f/a.tar.gz",
                 "digests": {"sha256": "a" * 64}, "yanked": True},
                {"filename": "d-1.0.tar.gz", "url": "",
                 "digests": {"sha256": "b" * 64}},
                {"filename": "d-1.0.tar.gz", "url": "https://f/c.tar.gz",
                 "digests": {"sha256": "c" * 64}},
            ],
        }
        artifacts = idx.PyPIIndex.translate(doc)["artifacts"]
        self.assertEqual([a["kind"] for a in artifacts], ["sdist"])
        self.assertTrue(artifacts[0]["url"].endswith("c.tar.gz"))


class TestCratesIndexEdges(unittest.TestCase):
    CLIENT_BASE = "http://mirror/api/v1"

    def test_malformed_crate_document_raises(self):
        with mock.patch.object(idx, "_fetch_json", return_value={"crate": {}}), \
                self.assertRaises(idx.IndexClientError) as ctx:
            idx.CratesIndex(self.CLIENT_BASE).release(
                "d", with_dependencies=False)
        self.assertIn("malformed crate document", str(ctx.exception))

    def test_no_releases_raises(self):
        with mock.patch.object(idx, "_fetch_json", return_value={"versions": []}), \
                self.assertRaises(idx.IndexClientError) as ctx:
            idx.CratesIndex(self.CLIENT_BASE).release(
                "d", with_dependencies=False)
        self.assertIn("no releases", str(ctx.exception))

    def test_dependencies_skips_non_dicts_and_missing_crate_id(self):
        deps_doc = {"dependencies": [
            "junk",
            {"req": "^1.0"},
            {"crate_id": "ok", "req": "^1.0", "kind": "normal"},
        ]}
        client = idx.CratesIndex(self.CLIENT_BASE)
        with mock.patch.object(idx, "_fetch_json", return_value=deps_doc):
            self.assertEqual(client.dependencies("d", "1.0"), {"ok": "^1.0"})

    def test_index_single_version_and_empty_num(self):
        doc = {"versions": [
            {"num": "1.0.0", "checksum": "a" * 64,
             "dl_path": "/api/v1/crates/d/1.0.0/download"},
            {"num": "", "checksum": "b" * 64},
        ]}
        client = idx.CratesIndex(self.CLIENT_BASE)
        with mock.patch.object(idx, "_fetch_json", return_value=doc):
            one = client.index("d", "1.0.0", with_dependencies=False)
            every = client.index("d", with_dependencies=False)
        self.assertEqual(set(one), {"1.0.0"})
        self.assertEqual(set(every), {"1.0.0"})


# ---------------------------------------------------------------------------
# harden.py
# ---------------------------------------------------------------------------
def _project_with_lock(directory: Path, *, fingerprint: str = "",
                       coherent: bool = True) -> None:
    NoviumManifest(name="m", version="1.0.0").save(directory)
    lock = {
        "lockfileVersion": 2,
        "packages": {
            "dep": {
                "name": "dep", "version": "1.0.0", "kind": "lang",
                "source": "", "checksum": "a" * 64 if coherent else "",
            },
        },
    }
    if fingerprint:
        lock["manifestFingerprint"] = fingerprint
    (directory / "novium.lock.json").write_text(json.dumps(lock), encoding="utf-8")


class TestAuditIacEdges(unittest.TestCase):
    def test_pixi_missing_name_and_empty_tasks(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pixi.toml").write_text("[project]\nversion = '1.0'\n", encoding="utf-8")
            details = " ".join(f.details for f in harden_mod.audit_iac(p))
            self.assertIn("[project].name is required", details)
            self.assertIn("[tasks] is empty", details)

    def test_invalid_pyproject_toml(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pyproject.toml").write_text("[project\nname = 'x'", encoding="utf-8")
            details = " ".join(f.details for f in harden_mod.audit_iac(p))
            self.assertIn("invalid TOML", details)

    def test_pyproject_without_project_or_build_system(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "pyproject.toml").write_text("[tool.demo]\nx = 1\n", encoding="utf-8")
            details = " ".join(f.details for f in harden_mod.audit_iac(p))
            self.assertIn("neither [project] nor [build-system]", details)

    def test_invalid_compose_yaml(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "docker-compose.yml").write_text("services: [unclosed\n", encoding="utf-8")
            details = " ".join(f.details for f in harden_mod.audit_iac(p))
            self.assertIn("invalid YAML", details)

    def test_missing_yaml_module_is_tolerated(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "docker-compose.yml").write_text("services:\n  web: {}\n", encoding="utf-8")
            with mock.patch.dict(sys.modules, {"yaml": None}):
                findings = harden_mod.audit_iac(p)
            self.assertEqual(findings, [])


class TestAuditCommandsEdges(unittest.TestCase):
    def test_non_string_command_is_flagged(self):
        findings = harden_mod.audit_commands({"bad": 123, "ok": "echo"})
        self.assertEqual(len(findings), 1)
        self.assertIn("must be a string, got int", findings[0].details)

    def test_collect_commands_includes_build_command(self):
        commands = harden_mod._collect_commands({"build": {"command": "cmake --build ."}})
        self.assertEqual(commands, {"build.command": "cmake --build ."})


class TestHardenProjectEdges(unittest.TestCase):
    def test_bad_lockfile_checksum_is_high_and_skips_ok(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _project_with_lock(p, coherent=False)
            rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any(f.severity == "HIGH" and f.title == "lockfile"
                                for f in rep.findings))
            self.assertFalse(any("checksums coherent" in label for label in rep.passes))

    def test_stale_fingerprint_is_medium(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _project_with_lock(p, fingerprint="stale")
            rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any(f.details.startswith("fingerprint stale")
                                for f in rep.findings))

    def test_stale_fingerprint_detected_in_legacy_lockfile_name(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _project_with_lock(p, fingerprint="stale")
            (p / "novium.lock.json").rename(p / "nupm.lock.json")
            rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any(f.details.startswith("fingerprint stale")
                                for f in rep.findings))

    def test_fingerprint_and_command_read_failures_are_tolerated(self):
        class _BrokenJson:
            @staticmethod
            def loads(*args, **kwargs):
                raise ValueError("bad json")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            _project_with_lock(p, fingerprint="stale")
            # A fake json module only affects harden's own json.loads calls,
            # leaving manifest/lockfile loading (their own globals) untouched.
            with mock.patch.object(harden_mod, "json", _BrokenJson):
                rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertFalse(rep.failed)
            self.assertFalse(any("command" in f.title for f in rep.findings))

    def test_corrupt_cache_entries_are_critical(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            cache = mock.MagicMock()
            cache.verify.return_value = {"corrupt": ["pkg-1", "pkg-2"]}
            with mock.patch("nupm.cache.PackageCache", return_value=cache):
                rep = harden_mod.harden_project(p, workspace_audit=False)
            crits = [f for f in rep.findings
                     if f.title == "cache" and f.severity == "CRITICAL"]
            self.assertEqual([f.details for f in crits],
                             ["corrupt entry: pkg-1", "corrupt entry: pkg-2"])

    def test_cache_verify_exception_is_medium(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            cache = mock.MagicMock()
            cache.verify.side_effect = RuntimeError("disk gone")
            with mock.patch("nupm.cache.PackageCache", return_value=cache):
                rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any(f.title == "cache" and f.severity == "MED"
                                and "verify skipped" in f.details
                                for f in rep.findings))

    def test_workspace_findings_are_filtered_by_severity(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            findings = [
                SimpleNamespace(severity="LOW", title="low", details="info"),
                SimpleNamespace(severity="HIGH", title="high", details="bad"),
            ]
            with mock.patch("nupm.workspace.WorkspaceManager") as manager:
                manager.return_value.audit.return_value = findings
                rep = harden_mod.harden_project(p, workspace_audit=True)
            ws = [f for f in rep.findings if f.title.startswith("workspace:")]
            self.assertEqual(len(ws), 1)
            self.assertEqual((ws[0].severity, ws[0].title), ("HIGH", "workspace: high"))

    def test_workspace_exception_is_tolerated(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            with mock.patch("nupm.workspace.WorkspaceManager",
                            side_effect=RuntimeError("no workspace")):
                rep = harden_mod.harden_project(p, workspace_audit=True)
            self.assertFalse(any(f.title.startswith("workspace:")
                                 for f in rep.findings))

    def test_iac_findings_extend_report(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            (p / "pixi.toml").write_text("[project]\nversion = '1'\n", encoding="utf-8")
            rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any("[project].name is required" in f.details
                                for f in rep.findings))

    def test_valid_iac_file_is_reported_as_ok(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            NoviumManifest(name="m", version="1.0.0").save(p)
            (p / "Dockerfile").write_text("FROM python:3.13\n", encoding="utf-8")
            rep = harden_mod.harden_project(p, workspace_audit=False)
            self.assertTrue(any(label.startswith("IaC: Dockerfile")
                                for label in rep.passes))


# ---------------------------------------------------------------------------
# registry.py
# ---------------------------------------------------------------------------
class TestAuthHeaders(unittest.TestCase):
    def test_bearer_token(self):
        env = {"NOVIUM_REGISTRY_TOKEN": "tok", "NOVIUM_REGISTRY_USER": "",
               "NOVIUM_REGISTRY_PASS": ""}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(reg._auth_headers(), {"Authorization": "Bearer tok",
                                                    "X-Nupm-Token": "tok"})

    def test_basic_auth(self):
        env = {"NOVIUM_REGISTRY_TOKEN": "", "NOVIUM_REGISTRY_USER": "u",
               "NOVIUM_REGISTRY_PASS": "p"}
        with mock.patch.dict(os.environ, env):
            headers = reg._auth_headers()
        self.assertEqual(headers["Authorization"], "Basic dTpw")


class TestLoadIndexEdges(unittest.TestCase):
    def test_oversized_index_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "registry.json"
            p.write_text('{"packages": {}}', encoding="utf-8")
            with mock.patch.object(reg, "INDEX_MAX_BYTES", 4), \
                    self.assertRaises(reg.RegistryError) as ctx:
                reg.PackageRegistry(p.as_uri()).load_index()
            self.assertIn("exceeds", str(ctx.exception))

    def test_unsupported_protocol(self):
        with self.assertRaises(reg.RegistryError) as ctx:
            reg.PackageRegistry("ftp://example/x.json").load_index()
        self.assertIn("Unsupported registry protocol", str(ctx.exception))

    def test_missing_packages_dictionary(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "registry.json"
            p.write_text('{"foo": 1}', encoding="utf-8")
            with self.assertRaises(reg.RegistryError) as ctx:
                reg.PackageRegistry(p.as_uri()).load_index()
            self.assertIn("'packages' dictionary", str(ctx.exception))

    def test_malformed_buckets_skipped_and_relative_refs_resolved(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            index = {
                "packages": {
                    "badbucket": "not-a-dict",
                    "good": {
                        "1.0.0": "not-a-dict",
                        "2.0.0": {
                            "source": "pkgs/a.nupkg",
                            "options": {"layout": "flat"},
                        },
                    },
                },
            }
            (d / "registry.json").write_text(json.dumps(index), encoding="utf-8")
            data = reg.PackageRegistry(d.as_uri()).load_index()
            entry = data["packages"]["good"]["2.0.0"]
            self.assertEqual(entry["layout"], "flat")
            self.assertTrue(entry["source"].startswith("file:"))
            self.assertTrue(entry["source"].endswith("pkgs/a.nupkg"))

    def test_empty_base_url_skips_url_rewriting(self):
        # Exercise the defensive `if not base_url` guard: a str subclass whose
        # rsplit result concatenates to an empty base URL. No network is used.
        class _EmptyJoin(str):
            def __add__(self, other):
                return ""

        class _OddUrl(str):
            def rsplit(self, *args, **kwargs):
                return [_EmptyJoin()]

        doc = {"packages": {"p": {"1.0": {"source": "x.nupkg"}}}}
        url = _OddUrl("http://mirror/registry.json")
        with mock.patch.object(reg, "_http_get_bytes",
                               return_value=json.dumps(doc).encode()):
            data = reg.PackageRegistry(url).load_index()
        self.assertEqual(data["packages"]["p"]["1.0"]["source"], "x.nupkg")


class TestDownloadSignatureEdges(unittest.TestCase):
    @staticmethod
    def _fake_parallel(url, dest, **kwargs):
        Path(dest).write_bytes(b"data")
        return None

    def test_bad_package_signature_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.nupkg"
            p.write_bytes(b"payload")
            with mock.patch.object(reg, "verify_package_signature",
                                   return_value=(False, "bad key")), \
                    self.assertRaises(reg.RegistrySignatureError) as ctx:
                reg.PackageRegistry().download_package(
                    p.as_uri(), signature={"value": "x"})
            self.assertIn("bad key", str(ctx.exception))

    def test_download_to_file_download_error(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(reg, "_download_parallel",
                                  side_effect=reg._DownloadError("boom")), \
                self.assertRaises(reg.RegistryError) as ctx:
            reg.PackageRegistry().download_package_to_file(
                "http://x/a.nupkg", Path(td) / "a.nupkg")
        self.assertIn("boom", str(ctx.exception))

    def test_download_to_file_malformed_signature(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "a.nupkg"
            with mock.patch.object(reg, "_download_parallel",
                                   side_effect=self._fake_parallel), \
                    self.assertRaises(reg.RegistrySignatureError) as ctx:
                reg.PackageRegistry().download_package_to_file(
                    "http://x/a.nupkg", dest, signature={"value": "sig"})
            self.assertIn("malformed signature", str(ctx.exception))
            self.assertFalse(dest.exists())

    def test_download_to_file_string_signature_is_malformed(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "a.nupkg"
            with mock.patch.object(reg, "_download_parallel",
                                   side_effect=self._fake_parallel), \
                    self.assertRaises(reg.RegistrySignatureError):
                reg.PackageRegistry().download_package_to_file(
                    "http://x/a.nupkg", dest, signature="just-a-string")
            self.assertFalse(dest.exists())

    def test_download_to_file_rejected_signature(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "a.nupkg"
            with mock.patch.object(reg, "_download_parallel",
                                   side_effect=self._fake_parallel), \
                    mock.patch.object(reg, "verify_signature_file",
                                      return_value=False), \
                    self.assertRaises(reg.RegistrySignatureError) as ctx:
                reg.PackageRegistry().download_package_to_file(
                    "http://x/a.nupkg", dest,
                    signature={"value": "sig", "public_key": "pub"})
            self.assertIn("signature rejected", str(ctx.exception))
            self.assertFalse(dest.exists())

    def test_download_to_file_valid_signature(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "a.nupkg"
            with mock.patch.object(reg, "_download_parallel",
                                   side_effect=self._fake_parallel), \
                    mock.patch.object(reg, "verify_signature_file",
                                      return_value=True):
                result = reg.PackageRegistry().download_package_to_file(
                    "http://x/a.nupkg", dest,
                    signature={"value": "sig", "public_key": "pub"})
            self.assertEqual(result, dest)
            self.assertTrue(dest.exists())


class TestServe(unittest.TestCase):
    def test_serve_prints_and_suppresses_keyboard_interrupt(self):
        class _FakeServer:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def serve_forever(self):
                raise KeyboardInterrupt

        with mock.patch.object(reg, "RegistryHTTPServer",
                               return_value=_FakeServer()) as server, \
                mock.patch.object(reg, "_make_registry_handler",
                                  return_value="handler"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                reg.PackageRegistry.serve(Path("/tmp/reg"),
                                          host="127.0.0.1", port=8123)
        output = buf.getvalue()
        self.assertIn("http://127.0.0.1:8123/", output)
        self.assertIn("Press Ctrl+C", output)
        server.assert_called_once()


# ---------------------------------------------------------------------------
# suggestions.py
# ---------------------------------------------------------------------------
class TestSuggestionPrompts(unittest.TestCase):
    @staticmethod
    def _stdin(is_tty: bool):
        return SimpleNamespace(isatty=lambda: is_tty)

    def test_empty_misspelled_returns_empty(self):
        self.assertEqual(sug.suggest_corrections("", ["math"]), [])

    def test_non_tty_prints_hint_and_returns_none(self):
        with mock.patch.object(sug.sys, "stdin", self._stdin(False)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = sug.prompt_install_correction("maths", ["math"])
        self.assertIsNone(result)
        self.assertIn("Closest match: 'math'", buf.getvalue())

    def test_tty_accepts_yes(self):
        with mock.patch.object(sug.sys, "stdin", self._stdin(True)), \
                mock.patch("builtins.input", return_value=" yes "):
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = sug.prompt_install_correction("maths", ["math", "physics"])
        self.assertEqual(result, "math")
        self.assertIn("Did you mean 'math'?", buf.getvalue())

    def test_tty_declines(self):
        with mock.patch.object(sug.sys, "stdin", self._stdin(True)), \
                mock.patch("builtins.input", return_value="no"), \
                redirect_stdout(io.StringIO()):
            result = sug.prompt_install_correction("maths", ["math"])
        self.assertIsNone(result)

    def test_tty_interruption_returns_none(self):
        with mock.patch.object(sug.sys, "stdin", self._stdin(True)), \
                mock.patch("builtins.input", side_effect=EOFError):
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = sug.prompt_install_correction("maths", ["math"])
        self.assertIsNone(result)
        self.assertEqual(buf.getvalue().splitlines()[-1], "")


if __name__ == "__main__":
    unittest.main()
