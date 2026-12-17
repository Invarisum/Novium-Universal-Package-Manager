"""Coverage-completion tests for the SBOM, signing, shell, lockfile, locking and
handler modules.

Every test is hermetic: it works inside a fresh ``TemporaryDirectory``, patches
environment variables it touches, and never reads or writes a real user cache,
trust store or shell profile.
"""
from __future__ import annotations

import base64
import builtins
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from nupm import locking, sbom, shell, signing
from nupm.cache import PackageCache
from nupm.cli import main
from nupm.handlers import get_handler, registered_handlers
from nupm.lockfile import LockEntry, Lockfile
from nupm.locking import FileLock
from nupm.manifest import NoviumManifest, SemVer
from nupm.resolver import ResolvedNode

SHA = "a" * 64


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _manifest(name: str = "app", version: str = "1.0.0", kind: str = "lang",
              license_name: str = "MIT") -> NoviumManifest:
    return NoviumManifest(name=name, version=version, kind=kind, license=license_name)


def _entry(name: str, version: str = "1.0.0", kind: str = "lang",
           source: str = "", checksum: str = SHA,
           dependencies: dict[str, str] | None = None,
           options: dict[str, object] | None = None) -> LockEntry:
    return LockEntry(
        name=name,
        version=SemVer.parse(version),
        kind=kind,
        source=source,
        checksum=checksum,
        dependencies=dependencies or {},
        options=options or {},
    )


def _variety_lock() -> Lockfile:
    """A lockfile that exercises hash/no-hash, license/no-license and prefix refs."""
    return Lockfile(packages={
        "lang:alpha": _entry(
            "lang:alpha", "1.0.0", "lang", "https://example/a.nupkg", SHA,
            dependencies={"beta": "^1.0", "lang:gamma": "^1"},
            options={"license": "MIT"}),
        "beta": _entry("beta", "2.0.0", "cabi", "", "not-a-sha256"),
        "gamma": _entry("gamma", "3.0.0", "lang", "", "", options={}),
    })


def _node(kind: str, *, name: str | None = None, source: str = "", checksum: str = "c",
          version: SemVer | None = None, options: dict[str, object] | None = None,
          dependencies: dict[str, str] | None = None) -> ResolvedNode:
    return ResolvedNode(
        name=name or f"pkg-{kind}",
        version=version or SemVer(1, 0, 0),
        kind=kind,
        source=source,
        checksum=checksum,
        dependencies=dependencies or {},
        options=options or {},
    )


# =========================================================================== #
# sbom.py
# =========================================================================== #
class TestSbomExtras(unittest.TestCase):
    def test_bom_ref_strips_kind_prefix(self):
        self.assertEqual(sbom._bom_ref("lang:alpha"), "alpha")
        self.assertEqual(sbom._bom_ref("alpha"), "alpha")
        self.assertEqual(sbom._bom_ref("cabi:lib:extra"), "lib:extra")

    def test_looks_sha256(self):
        self.assertTrue(sbom._looks_sha256("A" * 64))
        self.assertFalse(sbom._looks_sha256("g" * 64))
        self.assertFalse(sbom._looks_sha256("a" * 63))
        self.assertFalse(sbom._looks_sha256(""))

    def test_serial_number_is_stable_urn(self):
        a = sbom.serial_number("seed")
        self.assertTrue(a.startswith("urn:uuid:"))
        self.assertEqual(a, sbom.serial_number("seed"))
        self.assertNotEqual(a, sbom.serial_number("other"))

    def test_component_hash_purl_license_and_source(self):
        with_hash = sbom._component("lang:alpha", _entry(
            "lang:alpha", checksum="ABCDEF" + "0" * 58,
            source="https://x", options={"license": "Apache-2.0"}))
        self.assertEqual(with_hash["bom-ref"], "alpha")
        self.assertEqual(with_hash["hashes"],
                         [{"alg": "SHA-256", "content": ("abcdef" + "0" * 58)}])
        self.assertEqual(with_hash["purl"], "pkg:novium/lang/alpha@1.0.0")
        self.assertEqual(with_hash["licenses"], [{"license": {"name": "Apache-2.0"}}])
        self.assertEqual(
            {p["name"]: p["value"] for p in with_hash["properties"]},
            {"novium:kind": "lang", "novium:source": "https://x"})

        plain = sbom._component("beta", _entry("beta", checksum="short"))
        self.assertNotIn("hashes", plain)
        self.assertNotIn("purl", plain)
        self.assertNotIn("licenses", plain)
        self.assertEqual(
            {p["name"]: p["value"] for p in plain["properties"]}["novium:source"],
            "local")

    def test_build_sbom_graph_license_timestamp(self):
        manifest = _manifest()
        lock = _variety_lock()
        doc = sbom.build_sbom(manifest, lock, tool_version="9.9")
        self.assertEqual(doc["bomFormat"], "CycloneDX")
        self.assertEqual(doc["specVersion"], sbom.SPEC_VERSION)
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["metadata"]["tools"][0]["version"], "9.9")
        self.assertNotIn("timestamp", doc["metadata"])
        comps = {c["bom-ref"]: c for c in doc["components"]}
        self.assertEqual(set(comps), {"alpha", "beta", "gamma"})
        deps = {d["ref"]: d["dependsOn"] for d in doc["dependencies"]}
        self.assertEqual(deps["app"], ["alpha"])  # only top-level ref
        self.assertEqual(deps["alpha"], ["beta", "gamma"])
        self.assertNotIn("beta", deps)

        stamped = sbom.build_sbom(manifest, lock, timestamp="2020-01-01T00:00:00Z")
        self.assertEqual(stamped["metadata"]["timestamp"], "2020-01-01T00:00:00Z")

    def test_build_sbom_root_license_and_empty_lock(self):
        with_license = sbom.build_sbom(_manifest(license_name="MIT"), Lockfile())
        root = with_license["metadata"]["component"]
        self.assertEqual(root["licenses"], [{"license": {"name": "MIT"}}])
        self.assertEqual(with_license["dependencies"],
                         [{"ref": "app", "dependsOn": []}])
        no_license = sbom.build_sbom(_manifest(license_name=""), Lockfile())
        self.assertNotIn("licenses", no_license["metadata"]["component"])

    def test_license_report_with_and_without_lock(self):
        rows = sbom.license_report(_manifest(), None)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["root"])
        self.assertEqual(rows[0]["license"], "MIT")
        self.assertEqual(rows[0]["source"], "manifest")

        rows = sbom.license_report(_manifest(), _variety_lock())
        by_name = {r["name"]: r for r in rows}
        self.assertEqual(by_name["alpha"]["license"], "MIT")
        self.assertEqual(by_name["beta"]["license"], "UNKNOWN")
        self.assertEqual(by_name["gamma"]["license"], "UNKNOWN")
        self.assertEqual(by_name["gamma"]["source"], "local")

    def test_license_tokens(self):
        self.assertEqual(sbom._license_tokens("UNKNOWN"), set())
        self.assertEqual(sbom._license_tokens(" unknown "), set())
        self.assertEqual(sbom._license_tokens("MIT OR Apache-2.0"),
                         {"mit", "or", "apache-2.0"})

    def test_evaluate_license_policy_branches(self):
        rows = [
            {"name": "a", "license": "GPL-3.0 OR MIT"},
            {"name": "b", "license": "UNKNOWN"},
            {"name": "c", "license": "MIT"},
        ]
        denied = sbom.evaluate_license_policy(rows, deny=["gpl-3.0"])
        self.assertEqual([v["name"] for v in denied], ["a"])
        self.assertEqual(denied[0]["reason"], "denied license: gpl-3.0")

        not_allowed = sbom.evaluate_license_policy(rows, allow=["mit"])
        by_name = {v["name"]: v for v in not_allowed}
        self.assertEqual(by_name["b"]["reason"],
                         "license not allowed: UNKNOWN (not allowed)")
        self.assertNotIn("c", by_name)
        self.assertNotIn("a", by_name)

        # no deny/allow -> clean; deny alone never flags UNKNOWN
        self.assertEqual(sbom.evaluate_license_policy(rows), [])

    def test_spdx_id_and_package_defaults(self):
        self.assertEqual(sbom._spdx_id("cabi:lib-x"), "SPDXRef-Package-lib-x")
        pkg = sbom._spdx_package(None, "lib-x", "1.0.0", checksum="a" * 64)
        self.assertEqual(pkg["downloadLocation"], "NOASSERTION")
        self.assertEqual(pkg["licenseConcluded"], "NOASSERTION")
        self.assertEqual(pkg["licenseDeclared"], "NOASSERTION")
        self.assertEqual(pkg["externalRefs"][0]["referenceLocator"],
                         "pkg:novium/lang/lib-x@1.0.0")
        plain = sbom._spdx_package(None, "lib-x", "1.0.0")
        self.assertNotIn("checksums", plain)
        self.assertNotIn("externalRefs", plain)

    def test_build_spdx_relationships_timestamp_and_tool(self):
        doc = sbom.build_spdx(_manifest(), _variety_lock(), tool_version="2.0")
        self.assertEqual(doc["creationInfo"]["created"], sbom._EPOCH)
        self.assertEqual(doc["creationInfo"]["creators"], ["Tool: nupm-2.0"])
        rels = {(r["spdxElementId"], r["relationshipType"], r["relatedSpdxElement"])
                for r in doc["relationships"]}
        self.assertIn(("SPDXRef-DOCUMENT", "DESCRIBES", "SPDXRef-Package-app"), rels)
        self.assertIn(("SPDXRef-Package-alpha", "DEPENDS_ON", "SPDXRef-Package-beta"), rels)
        self.assertIn(("SPDXRef-Package-app", "DEPENDS_ON", "SPDXRef-Package-alpha"), rels)
        self.assertIn("SPDXRef-Package-gamma", {r[2] for r in rels if r[1] == "DEPENDS_ON"})

        stamped = sbom.build_spdx(_manifest(), Lockfile(),
                                  timestamp="2021-01-01T00:00:00Z")
        self.assertEqual(stamped["creationInfo"]["created"], "2021-01-01T00:00:00Z")
        self.assertEqual(stamped["creationInfo"]["creators"], ["Tool: nupm-unknown"])

    def test_build_workspace_cyclonedx_and_spdx(self):
        items = [(_manifest("one"), _variety_lock()), (_manifest("two"), Lockfile())]
        cd = sbom.build_workspace(items, "team:ws", "cyclonedx",
                                  tool_version="3", timestamp="2022-01-01T00:00:00Z")
        self.assertEqual(cd["metadata"]["component"]["name"], "team:ws")
        self.assertEqual(cd["metadata"]["timestamp"], "2022-01-01T00:00:00Z")
        ws_deps = next(d["dependsOn"] for d in cd["dependencies"] if d["ref"] == "ws")
        self.assertEqual(ws_deps, ["one", "two"])

        spdx = sbom.build_workspace(items, "team:ws", "spdx")
        self.assertEqual(spdx["creationInfo"]["created"], sbom._EPOCH)
        root_id = sbom._spdx_id("team:ws")
        contains = {r["relatedSpdxElement"] for r in spdx["relationships"]
                    if r["spdxElementId"] == root_id and r["relationshipType"] == "CONTAINS"}
        self.assertIn(sbom._spdx_id("one"), contains)
        self.assertIn(sbom._spdx_id("two"), contains)
        self.assertEqual(spdx["name"], "team:ws")

    def test_merge_helpers_are_deterministic(self):
        docs = [sbom.build_sbom(_manifest("one"), _variety_lock(), tool_version="1"),
                sbom.build_sbom(_manifest("two"), Lockfile(), tool_version="1")]
        a = sbom._merge_cyclonedx(docs, "ws", "1", "")
        b = sbom._merge_cyclonedx(docs, "ws", "1", "")
        self.assertEqual(a, b)
        sdocs = [sbom.build_spdx(_manifest("one"), _variety_lock()),
                 sbom.build_spdx(_manifest("two"), Lockfile())]
        self.assertEqual(sbom._merge_spdx(sdocs, "ws", "", ""),
                         sbom._merge_spdx(sdocs, "ws", "", ""))


class TestSbomCliExtras(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _project(self, name: str, pins: dict[str, str]) -> Path:
        d = self.base / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "novium.json").write_text(json.dumps(
            {"name": name, "version": "1.0.0", "kind": "lang", "license": "MIT"}),
            encoding="utf-8")
        lock = Lockfile(packages={
            n: _entry(n, v, checksum=SHA) for n, v in pins.items()})
        lock.save(d)
        return d

    def test_diff_added_removed_changed_json(self):
        a = self._project("before", {"keep": "1.0.0", "gone": "1.0.0"})
        b = self._project("after", {"keep": "2.0.0", "new": "3.0.0"})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["sbom", "--diff", str(a), str(b), "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual([x["name"] for x in payload["added"]], ["new"])
        self.assertEqual([x["name"] for x in payload["removed"]], ["gone"])
        self.assertEqual(payload["changed"],
                         [{"name": "keep", "from": "1.0.0", "to": "2.0.0"}])

    def test_diff_text_and_no_changes(self):
        a = self._project("before", {"keep": "1.0.0"})
        b = self._project("after", {"keep": "1.0.0"})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["sbom", "--diff", str(a), str(b)])
        self.assertEqual(rc, 0)
        self.assertIn("(no dependency changes)", buf.getvalue())

        changed = self._project("changed", {"keep": "1.0.0", "extra": "1.0.0"})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["sbom", "--diff", str(a), str(changed)])
        self.assertEqual(rc, 1)
        self.assertIn("[+] extra", buf.getvalue())

    def test_diff_accepts_sbom_and_lockfile_inputs(self):
        a = self._project("before", {"keep": "1.0.0"})
        b = self._project("after", {"keep": "9.0.0"})
        doc = sbom.build_sbom(_manifest("after"), Lockfile.load(b))
        (self.base / "bom.json").write_text(json.dumps(doc), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["sbom", "--diff", str(a / "novium.lock.json"),
                       str(self.base / "bom.json"), "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["changed"][0]["to"], "9.0.0")

    def test_diff_error_and_timestamp_and_out(self):
        bad = self.base / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main(["sbom", "--diff", str(bad), str(bad)])
        self.assertEqual(rc, 1)
        self.assertIn("nupm sbom --diff", err.getvalue())

        project = self._project("ts", {"x": "1.0.0"})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["sbom", "--path", str(project), "--timestamp"])
        self.assertEqual(rc, 0)
        self.assertIn("timestamp", json.loads(buf.getvalue())["metadata"])

        out = self.base / "out" / "sbom.json"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["sbom", "--path", str(project), "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertTrue(out.is_file())

    def test_sbom_error_paths(self):
        empty = self.base / "empty"
        empty.mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = main(["sbom", "--path", str(empty)])
        self.assertEqual(rc, 1)
        self.assertIn("nupm sbom", err.getvalue())

        only_manifest = self.base / "only"
        only_manifest.mkdir()
        (only_manifest / "novium.json").write_text(
            json.dumps({"name": "only", "version": "1.0.0"}), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = main(["sbom", "--path", str(only_manifest)])
        self.assertEqual(rc, 0)
        self.assertIn("no lockfile found", err.getvalue())


# =========================================================================== #
# signing.py
# =========================================================================== #
class TestSigningExtras(unittest.TestCase):
    def test_canonical_json_deterministic(self):
        a = signing.canonical_json({"b": 1, "a": [2, 3]})
        b = signing.canonical_json({"a": [2, 3], "b": 1})
        self.assertEqual(a, b)
        self.assertEqual(a, b'{"a":[2,3],"b":1}')

    def test_key_id(self):
        pub = base64.b64encode(b"x" * 32).decode("ascii")
        kid = signing.key_id(pub)
        self.assertTrue(kid.startswith("ed25519:"))
        self.assertEqual(len(kid), len("ed25519:") + 16)

    def test_crypto_unavailable_paths(self):
        with patch.object(signing, "crypto_available", return_value=False):
            with self.assertRaises(signing.SigningError):
                signing.generate_keypair()
            ok, reason = signing._check_block(
                {"public_key": "x", "value": "y"}, b"data", None)
            self.assertFalse(ok)
            self.assertEqual(reason, "cryptography not installed")

        real_import = builtins.__import__

        def _no_crypto(name, *args, **kwargs):
            if name == "cryptography.hazmat.primitives.asymmetric":
                raise ImportError("crypto disabled for test")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=_no_crypto):
            self.assertFalse(signing.crypto_available())

    @unittest.skipUnless(signing.crypto_available(), "cryptography not installed")
    def test_keypair_bytes_and_index(self):
        kp = signing.generate_keypair()
        self.assertEqual(signing.public_from_private(kp.private_key), kp.public_key)
        self.assertEqual(kp.key_id, signing.key_id(kp.public_key))
        data = b"payload"
        sig = signing.sign_bytes(data, kp.private_key)
        self.assertTrue(signing.verify_bytes(data, sig, kp.public_key))
        self.assertFalse(signing.verify_bytes(b"tampered", sig, kp.public_key))
        self.assertFalse(signing.verify_bytes(data, "%%%%", kp.public_key))
        self.assertFalse(signing.verify_bytes(data, sig, base64.b64encode(b"bad").decode()))

        signed = signing.sign_index({"a": 1}, kp.private_key, publisher="acme")
        block = signed["signature"]
        self.assertEqual(block["algo"], "ed25519")
        self.assertEqual(block["key_id"], kp.key_id)
        self.assertEqual(block["publisher"], "acme")
        ok, reason = signing.verify_index_signature(signed)
        self.assertTrue(ok, reason)

    @unittest.skipUnless(signing.crypto_available(), "cryptography not installed")
    def test_check_block_malformed_branches(self):
        kp = signing.generate_keypair()
        sig = signing.sign_bytes(b"data", kp.private_key)
        good = {"algo": "ed25519", "key_id": kp.key_id, "publisher": "acme",
                "public_key": kp.public_key, "value": sig}

        self.assertEqual(signing._check_block(None, b"data", None)[1], "unsigned")
        self.assertEqual(signing._check_block("x", b"data", None)[1], "unsigned")
        bad_algo = {**good, "algo": "rsa"}
        self.assertIn("unsupported algo", signing._check_block(bad_algo, b"data", None)[1])
        self.assertEqual(signing._check_block({"public_key": "x"}, b"data", None)[1],
                         "malformed signature block")
        self.assertEqual(signing._check_block(
            {**good, "value": "%%%%"}, b"data", None)[1], "signature does not verify")
        self.assertEqual(signing._check_block(
            {**good, "value": signing.sign_bytes(b"other", kp.private_key)},
            b"data", None)[1], "signature does not verify")

        store = signing.TrustStore(self._trust_path())
        with patch.object(store, "check", side_effect=signing.TrustError("no trust")):
            ok, reason = signing._check_block(good, b"data", store)
        self.assertFalse(ok)
        self.assertEqual(reason, "no trust")
        ok, reason = signing._check_block(good, b"data", None)
        self.assertTrue(ok, reason)

        # verify_package_signature is a thin wrapper over _check_block
        self.assertTrue(signing.verify_package_signature(b"data", good)[0])

    def _trust_path(self) -> Path:
        return Path(tempfile.mkdtemp(prefix="nupm-trust-")) / "trust.json"

    def test_default_trust_store_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            override = str(Path(td) / "custom.json")
            with patch.dict(os.environ, {"NOVIUM_TRUST_STORE": override}):
                store = signing.default_trust_store()
            self.assertEqual(store.path, Path(override))
        with patch.dict(os.environ, {"NOVIUM_TRUST_STORE": ""}):
            store = signing.default_trust_store()
        self.assertEqual(store.path.name, "trusted_keys.json")
        self.assertEqual(store.path.parent.name, ".novium")


@unittest.skipUnless(signing.crypto_available(), "cryptography not installed")
class TestTrustStoreExtras(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.path = Path(self._td.name) / "trust.json"

    def tearDown(self):
        self._td.cleanup()

    def test_load_missing_and_corrupt_file(self):
        store = signing.TrustStore(self.path)
        self.assertEqual(store.as_dict(), {"keys": {}, "publishers": {}})
        self.path.write_text("{not json", encoding="utf-8")
        # Fail closed: a corrupted trust store must never become an empty TOFU
        # store that silently accepts a new key.
        with self.assertRaises(signing.TrustError):
            signing.TrustStore(self.path)

    def test_pin_key_for_id_and_locked_checks(self):
        kp = signing.generate_keypair()
        store = signing.TrustStore(self.path)
        kid = store.pin_key(kp.public_key)
        self.assertEqual(kid, kp.key_id)
        self.assertEqual(store.key_for_id(kid), kp.public_key)
        self.assertEqual(store.pinned_key("acme"), None)

        # locked store: unknown key refused, missing publisher refused, wrong
        # publisher pin refused, pinned publisher accepted.
        with self.assertRaises(signing.TrustError):
            store.check("acme", kp.key_id, kp.public_key)
        store.pin_publisher("acme", kp.public_key)
        store.check("acme", kp.key_id, kp.public_key)
        # A locked store demands a publisher name even when the key is known.
        with self.assertRaises(signing.TrustError):
            store.check("", kp.key_id, kp.public_key)
        other = signing.generate_keypair()
        store._keys[other.key_id] = other.public_key
        with self.assertRaises(signing.TrustError):
            store.check("acme", other.key_id, other.public_key)

    def test_remove_publisher_existed_and_missing(self):
        kp = signing.generate_keypair()
        store = signing.TrustStore(self.path)
        self.assertFalse(store.remove_publisher("ghost"))
        store.pin_publisher("acme", kp.public_key)
        self.assertTrue(store.remove_publisher("acme"))
        self.assertIsNone(store.pinned_key("acme"))

    def test_rotate_publisher_errors(self):
        kp = signing.generate_keypair()
        store = signing.TrustStore(self.path)
        with self.assertRaises(signing.TrustError):
            store.rotate_publisher("", kp.public_key)
        with self.assertRaises(signing.TrustError):
            store.rotate_publisher("ghost", kp.public_key)

    def test_tofu_key_id_pins_different_key(self):
        kp = signing.generate_keypair()
        store = signing.TrustStore(self.path)
        # Seed the store with a real key, then present the same id with a
        # different public key body: TOFU detects the mismatch.
        store.check("acme", kp.key_id, kp.public_key)
        store._locked = False
        store._keys[kp.key_id] = "different-bytes"
        with self.assertRaises(signing.TrustError):
            store.check("acme", kp.key_id, kp.public_key)

    def test_persist_roundtrip(self):
        kp = signing.generate_keypair()
        signing.TrustStore(self.path).pin_publisher("acme", kp.public_key)
        reloaded = signing.TrustStore(self.path)
        self.assertEqual(reloaded.pinned_key("acme"), kp.key_id)
        self.assertTrue(reloaded._locked)
        self.assertIn("locked", self.path.read_text(encoding="utf-8"))


# =========================================================================== #
# shell.py
# =========================================================================== #
class TestShellExtras(unittest.TestCase):
    def test_quote_helpers(self):
        self.assertEqual(shell._ps_q("a'b"), "'a''b'")
        self.assertEqual(shell._sh_q("a'b"), "'a'\\''b'")

    def test_parse_env_assignment(self):
        self.assertEqual(shell.parse_env_assignment(" A=1=2 "), ("A", "1=2 "))
        self.assertEqual(shell.parse_env_assignment("NAME"), ("NAME", ""))
        with self.assertRaises(ValueError):
            shell.parse_env_assignment("1BAD=x")
        with self.assertRaises(ValueError):
            shell.parse_env_assignment("A-B=x")
        with self.assertRaises(ValueError):
            shell.parse_env_assignment("=x")

    def test_env_items_dedupe_last_wins(self):
        root = Path("/tmp/root")
        items = dict(shell._env_items(["A=1", "A=2", "B"], root))
        self.assertEqual(items["A"], "2")
        self.assertEqual(items["B"], "")
        self.assertEqual(items["NOVIUM_HOME"], str(root))

    def test_discover_root_and_resolve_root(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "novium.py").write_text("", encoding="utf-8")
            (base / "novium-upm.py").write_text("", encoding="utf-8")
            self.assertEqual(shell.discover_root(base), base.resolve())

            explicit = str(base / "sub")
            self.assertEqual(shell.resolve_root(explicit), (base / "sub").resolve())
            with patch.dict(os.environ, {"NOVIUM_HOME": str(base)}):
                self.assertEqual(shell.resolve_root(), base.resolve())
            with patch.dict(os.environ, {"NOVIUM_HOME": str(base / "missing")}), \
                    patch.object(shell, "discover_root", return_value=base) as disc:
                self.assertEqual(shell.resolve_root(), base)
                disc.assert_called_once_with()

        # A directory whose ancestry has no marker files -> not discovered.
        with tempfile.TemporaryDirectory() as td2:
            self.assertIsNone(shell.discover_root(Path(td2)))
        with patch.dict(os.environ, {"NOVIUM_HOME": ""}), \
                patch.object(shell, "discover_root", return_value=None):
            self.assertIsNone(shell.resolve_root())

    def test_render_powershell_branches(self):
        root = Path("/tmp/r")
        with_root = shell.render_powershell(["FOO=a'b"], root, python="py'3")
        self.assertIn(f"checkout {root}", with_root)
        self.assertIn("$env:FOO = 'a''b'", with_root)
        self.assertIn("function global:nupm", with_root)
        self.assertIn("py''3", with_root)
        self.assertTrue(with_root.endswith(shell.END + "\n"))
        no_root = shell.render_powershell()
        self.assertIn("installed PATH shims", no_root)
        self.assertIn("no shim found on PATH", no_root)

    def test_render_posix_branches(self):
        with_root = shell.render_posix(["FOO=a'b"], Path("/tmp/r"))
        self.assertIn("export FOO='a'\\''b'", with_root)
        self.assertIn("nupm() {", with_root)
        self.assertIn("novium-upm.py", with_root)
        no_root = shell.render_posix()
        self.assertIn("command nupm", no_root)

    def test_render_dispatch_and_rejections(self):
        self.assertIn("function global:nupm", shell.render("PWSH"))
        self.assertIn("novium_env_list()", shell.render(" bash "))
        self.assertIn("command novium", shell.render("zsh"))
        with self.assertRaises(ValueError):
            shell.render("fish")
        with self.assertRaises(ValueError):
            shell.render("bash", root=Path("bad\npath"))
        with self.assertRaises(ValueError):
            shell.render("bash", python="py\rthon")

    def test_default_profile(self):
        home = Path.home()
        self.assertEqual(shell.default_profile("pwsh"),
                         home / "Documents" / "PowerShell" / "Microsoft.PowerShell_profile.ps1")
        self.assertEqual(shell.default_profile("powershell"),
                         home / "Documents" / "WindowsPowerShell" / "profile.ps1")
        self.assertEqual(shell.default_profile("zsh"), home / ".zshrc")
        self.assertEqual(shell.default_profile("bash"), home / ".bashrc")

    def test_install_idempotent_and_existing_content(self):
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td) / "deep" / "profile"
            snippet = shell.BEGIN + "\nbody\n" + shell.END + "\n"
            self.assertEqual(shell.install(snippet, profile), profile)
            self.assertEqual(profile.read_text(encoding="utf-8"), snippet)

            # Re-installing replaces the managed block and keeps user content.
            profile.write_text("# mine\n" + snippet + "# tail\n", encoding="utf-8")
            second = shell.BEGIN + "\nnew\n" + shell.END + "\n"
            shell.install(second, profile)
            content = profile.read_text(encoding="utf-8")
            self.assertIn("# mine", content)
            self.assertIn("new", content)
            self.assertIn("# tail", content)
            self.assertNotIn("body", content)
            self.assertEqual(content.count(shell.BEGIN), 1)

    def test_render_prompt_all_themes(self):
        self.assertEqual(shell.render_prompt("app", "3.13", "ok", "ok"),
                         "app | rt:3.13 | deps:ok | tools:ok")
        self.assertEqual(shell.render_prompt("app", "3.13", "ok", "ok", theme="compact"),
                         "app rt=3.13 deps=ok tools=ok")
        self.assertEqual(shell.render_prompt("app", "3.13", "ok", "ok", theme="minimal"),
                         "app")
        self.assertEqual(shell.render_prompt("app", "3.13", "stale", "missing",
                                             theme="minimal"), "app!")
        with self.assertRaises(ValueError):
            shell.render_prompt("app", "3.13", "ok", "ok", theme="fancy")

    def test_render_prompt_color(self):
        colored = shell.render_prompt("app", "3.13", "stale", "ok", theme="color")
        self.assertIn("\033[36m", colored)
        self.assertIn("\033[33m", colored)  # stale -> yellow
        self.assertIn("\033[32m", colored)  # ok -> green
        plain = shell.render_prompt("app", "3.13", "ok", "ok", theme="color",
                                    use_color=False)
        self.assertNotIn("\033[", plain)
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            no_color = shell.render_prompt("app", "3.13", "ok", "ok", theme="color")
        self.assertNotIn("\033[", no_color)


# =========================================================================== #
# lockfile.py
# =========================================================================== #
class TestLockfileExtras(unittest.TestCase):
    def test_entry_to_dict_optional_fields(self):
        self.assertEqual(
            _entry("x").to_dict(),
            {"name": "x", "version": "1.0.0", "kind": "lang", "source": "", "checksum": SHA})
        full = _entry("x", dependencies={"y": "^1"}, options={"license": "MIT"}).to_dict()
        self.assertEqual(full["dependencies"], {"y": "^1"})
        self.assertEqual(full["options"], {"license": "MIT"})

    def test_content_hash_and_to_dict_modes(self):
        lock = _variety_lock()
        self.assertEqual(len(lock.compute_content_hash()), 64)
        self.assertEqual(lock.to_dict()["contentHash"], lock.compute_content_hash())
        self.assertNotIn("generatedAt", lock.to_dict())
        self.assertIn("generatedAt", lock.to_dict(reproducible=False))
        self.assertNotIn("target", lock.to_dict())
        lock.target = "novium_n1"
        self.assertEqual(lock.to_dict()["target"], "novium_n1")
        self.assertTrue(lock.to_json().endswith("\n"))

    def test_reproducible_resolution(self):
        self.assertFalse(Lockfile._reproducible(False))
        self.assertTrue(Lockfile._reproducible(True))
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(Lockfile._reproducible(None))
        with patch.dict(os.environ, {"NOVIUM_LOCK_TIMESTAMP": "1"}, clear=True):
            self.assertFalse(Lockfile._reproducible(None))
        with patch.dict(os.environ, {"NOVIUM_LOCK_DETERMINISTIC": "1"}, clear=True):
            self.assertTrue(Lockfile._reproducible(None))

    def test_save_default_and_explicit_directory(self):
        with tempfile.TemporaryDirectory() as td:
            lock = Lockfile(packages={"x": _entry("x")})
            target = lock.save(Path(td) / "nested")
            self.assertTrue(target.is_file())
            self.assertEqual(lock.content_hash, lock.compute_content_hash())
            with patch.object(Path, "cwd", return_value=Path(td)):
                default = lock.save()
            self.assertEqual(default, Path(td) / "novium.lock.json")

    def test_from_dict_defaults_and_bad_shapes(self):
        empty = Lockfile.from_dict({})
        self.assertEqual(empty.version, 1)
        self.assertEqual(empty.packages, {})
        self.assertTrue(empty.platform)
        self.assertTrue(empty.arch)
        self.assertTrue(empty.python)

        weird = Lockfile.from_dict({
            "packages": ["not", "a", "dict"],
            "lang:alpha": 1,
            "lockfileVersion": "3",
            "generatedAt": "ts",
            "platform": "p", "arch": "a", "python": "py", "target": "t",
            "contentHash": "h",
        })
        self.assertEqual(weird.version, 3)
        self.assertEqual(weird.generated_at, "ts")
        self.assertEqual(weird.target, "t")
        self.assertEqual(weird.content_hash, "h")

        with_pkgs = Lockfile.from_dict({
            "packages": {
                "a": {"version": "2.3.4"},
                "b": "not a dict",
            }})
        self.assertEqual(str(with_pkgs.packages["a"].version), "2.3.4")
        self.assertEqual(with_pkgs.packages["a"].kind, "lang")
        self.assertNotIn("b", with_pkgs.packages)

    def test_load_variants(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            self.assertIsNone(Lockfile.load(base / "missing"))
            self.assertIsNone(Lockfile.load(base))  # dir without any candidate

            lock = Lockfile(packages={"x": _entry("x")})
            lock.save(base)
            loaded = Lockfile.load(base)
            self.assertIn("x", loaded.packages)
            self.assertIn("x", Lockfile.load(base / "novium.lock.json").packages)

            (base / "broken.lock.json").write_text("{oops", encoding="utf-8")
            self.assertIsNone(Lockfile.load(base / "broken.lock.json"))

    def test_verify_checksums(self):
        lock = Lockfile(packages={"x": _entry("x", checksum="")})
        self.assertTrue(any("missing checksum" in p for p in lock.verify_checksums()))

        same_kind = Lockfile(packages={
            "a": _entry("a", kind="lang"),
            "b": _entry("b", kind="lang"),
            "lang:c": _entry("lang:c", kind="lang"),
        })
        self.assertEqual(same_kind.verify_checksums(), [])

        class BadVersion:
            def __str__(self):
                raise RuntimeError("bad version")

        bad = _entry("bad")
        bad.version = BadVersion()  # type: ignore[assignment]
        problems = Lockfile(packages={"bad": bad}).verify_checksums()
        self.assertTrue(any("bad version" in p for p in problems))

    def test_verify_content_hash(self):
        lock = Lockfile(packages={"x": _entry("x")})
        self.assertTrue(any("absent" in p for p in lock.verify_content_hash()))
        lock.content_hash = "0" * 64
        self.assertTrue(any("mismatch" in p for p in lock.verify_content_hash()))
        lock.content_hash = lock.compute_content_hash()
        self.assertEqual(lock.verify_content_hash(), [])


# =========================================================================== #
# locking.py
# =========================================================================== #
class TestFileLockExtras(unittest.TestCase):
    def test_acquire_release_and_context(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "nested" / "lock"
            lock = FileLock(path)
            with lock as acquired:
                self.assertIs(acquired, lock)
                self.assertIsNotNone(lock._fh)
                self.assertTrue(path.is_file())
            self.assertIsNone(lock._fh)
            # A second, independent lock on the same path also works.
            with FileLock(path):
                pass

    def test_release_without_acquire(self):
        lock = FileLock(Path("unused.lock"))
        lock.release()  # must be a no-op
        self.assertIsNone(lock._fh)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            lock = FileLock(Path(td) / "lock", timeout=0.01, poll=0.0)
            with patch.object(FileLock, "_lock", side_effect=OSError("busy")), \
                    patch("nupm.locking.time.monotonic", side_effect=[0.0, 1.0]), \
                    self.assertRaises(TimeoutError):
                lock.acquire()
            self.assertIsNone(lock._fh)

    def test_retry_then_acquire(self):
        with tempfile.TemporaryDirectory() as td:
            lock = FileLock(Path(td) / "lock", timeout=1.0, poll=0.0)
            with patch.object(FileLock, "_lock", side_effect=[OSError("busy"), None]), \
                    patch.object(FileLock, "_unlock"), \
                    patch("nupm.locking.time.monotonic", side_effect=[0.0, 0.0, 2.0]), \
                    patch("nupm.locking.time.sleep") as sleep:
                self.assertIs(lock.acquire(), lock)
                sleep.assert_called_once_with(0.0)
                lock.release()

    def test_exception_propagates_and_releases(self):
        with tempfile.TemporaryDirectory() as td:
            lock = FileLock(Path(td) / "lock")
            with self.assertRaises(RuntimeError), lock:
                raise RuntimeError("boom")
            self.assertIsNone(lock._fh)

    @unittest.skipIf(sys.platform == "win32", "POSIX-only: os.name='posix' raises on Windows")
    def test_posix_lock_and_unlock_branches(self):
        # Force the non-Windows branch with a fake fcntl so it is covered on
        # every platform (the real module only imports fcntl on POSIX).
        flock = MagicMock()
        fake_fcntl = SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4, LOCK_UN=8)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "lock"
            # Patch the os module *as seen by locking*: a global os.name =
            # "posix" makes pathlib build PosixPath on Windows (raises < 3.13).
            with patch.object(locking, "os", SimpleNamespace(name="posix")), \
                    patch.object(locking, "fcntl", fake_fcntl, create=True):
                lock = FileLock(path)
                lock._fh = open(path, "a+")  # noqa: SIM115
                try:
                    lock._lock()
                    flock.assert_called_once()
                    lock._unlock()
                    self.assertEqual(flock.call_count, 2)
                finally:
                    lock._fh.close()
                    lock._fh = None


# =========================================================================== #
# handlers/*
# =========================================================================== #
class TestHandlerExtras(unittest.TestCase):
    def test_abstract_base_bodies(self):
        from nupm.handlers.base import PackageHandler

        # Abstract methods cannot be instantiated, but their (pass) bodies are
        # still reachable by calling the function objects directly.
        self.assertIsNone(PackageHandler.kind.fget(None))
        self.assertIsNone(PackageHandler.install(None, None, None, None))
        self.assertIsNone(PackageHandler.post_install(None, None, None))

    def test_registry_defaults_and_lookup(self):
        kinds = set(registered_handlers())
        self.assertEqual(kinds,
                         {"lang", "cabi", "model", "dataset", "crate",
                          "python", "skill", "hardware", "winget"})
        self.assertEqual(get_handler("lang").kind, "lang")
        self.assertEqual(get_handler("CABI").kind, "cabi")
        self.assertEqual(get_handler("does-not-exist").kind, "lang")

    def test_install_from_source_file_every_handler(self):
        for kind in sorted(registered_handlers()):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                proj = base / "proj"
                proj.mkdir()
                src = base / "payload.bin"
                src.write_bytes(b"payload")
                cache = PackageCache(custom_root=base / "cache")
                dest = get_handler(kind).install(
                    _node(kind, source=str(src)), proj, cache)
                self.assertTrue(dest.is_dir())
                self.assertEqual((dest / "payload.bin").read_bytes(), b"payload")
                meta = json.loads((dest / ".novium-package.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["kind"], kind)

    def test_install_source_missing_path(self):
        # An explicit source that does not exist is silently ignored; this
        # covers the ``exists() is False`` arm of every handler's install.
        for kind in sorted(registered_handlers()):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                proj = base / "proj"
                proj.mkdir()
                cache = PackageCache(custom_root=base / "cache")
                dest = get_handler(kind).install(
                    _node(kind, source=str(base / "does-not-exist")), proj, cache)
                self.assertTrue((dest / ".novium-package.json").is_file())

    def test_install_no_source_no_cache(self):
        for kind in sorted(registered_handlers()):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                proj = base / "proj"
                proj.mkdir()
                cache = PackageCache(custom_root=base / "cache")
                dest = get_handler(kind).install(_node(kind), proj, cache)
                self.assertTrue((dest / ".novium-package.json").is_file())

    def test_ignore_filter_and_copy_tree(self):
        from nupm.handlers.base import copy_tree, ignore_filter

        ignore = ignore_filter(["*.log", "skipme"])
        self.assertEqual(set(ignore("d", ["a.log", "skipme", "keep.txt"])),
                         {"a.log", "skipme"})
        default_ignore = ignore_filter()
        self.assertEqual(default_ignore("d", ["__pycache__", "keep.txt"]),
                         ["__pycache__"])
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "src"
            src.mkdir()
            (src / "keep.txt").write_text("x", encoding="utf-8")
            (src / ".git").mkdir()
            (src / ".git" / "config").write_text("x", encoding="utf-8")
            dst = base / "dst"
            dst.mkdir()
            copy_tree(src, dst, dirs_exist_ok=True)
            self.assertTrue((dst / "keep.txt").is_file())
            self.assertFalse((dst / ".git").exists())

    def test_lang_post_install_entries_and_skip(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            node = _node("lang", name="mylib", options={"x": 1})
            dest = get_handler("lang").install(node, proj, cache)
            for ext in (".nom", ".nom", ".nom"):
                (dest / f"entry{ext}").write_text("", encoding="utf-8")
            get_handler("lang").post_install(proj, [_node("python"), node])
            data = json.loads((proj / ".novium" / "modules.json").read_text(encoding="utf-8"))
            self.assertIn("mylib", data["modules"])
            entries = data["modules"]["mylib"]["entries"]
            self.assertEqual(len(entries), 3)
            self.assertNotIn("pkg-python", data["modules"])

    def test_model_post_install_weight_extensions(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            node = _node("model", name="m", options={
                "format": "safetensors", "quantization": "q8", "ctx_len": 8192})
            dest = get_handler("model").install(node, proj, cache)
            (dest / "weights.safetensors").write_bytes(b"w")
            get_handler("model").post_install(proj, [node])
            data = json.loads((proj / ".novium" / "models.json").read_text(encoding="utf-8"))
            entry = data["models"]["m"]
            self.assertEqual(entry["format"], "safetensors")
            self.assertEqual(entry["quantization"], "q8")
            self.assertTrue(entry["weights_path"].endswith("weights.safetensors"))

            other = _node("model", name="empty")
            get_handler("model").install(other, proj, cache)
            get_handler("model").post_install(proj, [other])
            data = json.loads((proj / ".novium" / "models.json").read_text(encoding="utf-8"))
            self.assertEqual(data["models"]["empty"]["weights_path"], "")
            self.assertEqual(data["models"]["empty"]["format"], "gguf")

    def test_cabi_install_source_exists_but_not_file_or_dir(self):
        # A path that exists yet is neither a regular file nor a directory
        # (e.g. a device/special file) exercises the final arm of the chain.
        import nupm.handlers.cabi_handler as cabi_mod

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            proj.mkdir()
            cache = PackageCache(custom_root=Path(td) / "cache")
            special = MagicMock()
            special.exists.return_value = True
            special.is_dir.return_value = False
            special.is_file.return_value = False
            special.name = "special"
            special.resolve.return_value = special
            with patch.object(cabi_mod, "Path", return_value=special):
                dest = get_handler("cabi").install(
                    _node("cabi", source="special-source"), proj, cache)
            self.assertTrue((dest / ".novium-package.json").is_file())

    def test_cabi_post_install_no_pkgconfig(self):
        from nupm.cpp import CLayout

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            node = _node("cabi", name="native")
            get_handler("cabi").install(node, proj, cache)
            # An empty layout makes write_pkgconfig return None.
            with patch("nupm.cpp.discover_layout", return_value=CLayout()):
                get_handler("cabi").post_install(proj, [node])
            data = json.loads((proj / ".novium-cdeps.json").read_text(encoding="utf-8"))
            self.assertEqual(data["pkgconfig_dirs"], [])

    def test_cabi_post_install_options_and_skip(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            cabi = _node("cabi", name="native", options={
                "include": "inc", "symbols": ["init"], "cflags": ["-O2"],
                "defines": ["FOO"], "description": "native lib"})
            dest = get_handler("cabi").install(cabi, proj, cache)
            (dest / "inc").mkdir()
            (dest / "libnative.so").write_bytes(b"x")
            # A non-cabi node carrying c_dependencies is also considered.
            extra = _node("lang", name="extra", options={"c_dependencies": [1]})
            get_handler("cabi").install(extra, proj, cache)
            get_handler("cabi").post_install(proj, [_node("python"), cabi, extra])
            data = json.loads((proj / ".novium-cdeps.json").read_text(encoding="utf-8"))
            self.assertIn("init", data["required_symbols"])
            self.assertIn("-O2", data["c_flags"])
            self.assertIn("-DFOO", data["c_flags"])
            self.assertTrue(data["pkgconfig_dirs"])

            # Empty list still produces a coherent (empty) cdeps file.
            get_handler("cabi").post_install(proj, [])
            data = json.loads((proj / ".novium-cdeps.json").read_text(encoding="utf-8"))
            self.assertEqual(data["libraries"], [])

    def test_crate_post_install_no_cargo_toml(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            node = _node("crate")
            get_handler("crate").install(node, proj, cache)
            get_handler("crate").post_install(proj, [node])
            self.assertFalse((proj / ".novium" / "Cargo.patch.toml").exists())

            (proj / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
            get_handler("crate").post_install(proj, [_node("python")])
            self.assertFalse((proj / ".novium" / "Cargo.patch.toml").exists())
            get_handler("crate").post_install(proj, [node])
            self.assertTrue((proj / ".novium" / "Cargo.patch.toml").is_file())

    def test_index_post_install_defaults_and_skip(self):
        # Empty options exercise each handler's default-value branches.
        scenarios = [
            ("dataset", ".novium/datasets.json", "datasets",
             {"chunks": 0, "dim": 768, "metric": "cosine"}),
            ("hardware", ".novium/hardware_targets.json", "targets",
             {"target": "aism_core", "clock_mhz": 1000}),
            ("skill", ".novium/mcp_registry.json", "mcpServers",
             {"protocol": "mcp"}),
        ]
        for kind, rel, key, expected in scenarios:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                proj = Path(td)
                cache = PackageCache(custom_root=proj / "cache")
                node = _node(kind, name="pkg")
                handler = get_handler(kind)
                handler.install(node, proj, cache)
                handler.post_install(proj, [_node("lang"), node])
                data = json.loads((proj / rel).read_text(encoding="utf-8"))[key]
                self.assertIn("pkg", data)
                for field, value in expected.items():
                    self.assertEqual(data["pkg"][field], value)
                if kind == "skill":
                    self.assertTrue(data["pkg"]["entry_path"].endswith("tools/main.py"))

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            cache = PackageCache(custom_root=proj / "cache")
            node = _node("python", name="pkg")
            get_handler("python").install(node, proj, cache)
            get_handler("python").post_install(proj, [_node("lang"), node])
            content = (proj / ".novium" / "requirements.lock.txt").read_text(encoding="utf-8")
            self.assertIn("pkg==1.0.0", content)


if __name__ == "__main__":
    unittest.main()
