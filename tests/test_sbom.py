"""CycloneDX SBOM and license inventory derived from the lockfile."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from nupm.cli import main
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.sbom import (
    build_sbom,
    build_spdx,
    evaluate_license_policy,
    license_report,
    serial_number,
)


def _project(td: Path) -> Path:
    (td / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "kind": "lang", "license": "MIT"}),
        encoding="utf-8")
    lock = Lockfile(packages={
        "acme": LockEntry("acme", SemVer.parse("1.0.0"), "lang",
                          "file://acme.nupkg", "a" * 64,
                          dependencies={"lib": "^1.0"},
                          options={"license": "Apache-2.0"}),
        "lib": LockEntry("lib", SemVer.parse("1.2.0"), "lang",
                         "file://lib.nupkg", "b" * 64),
        "copyleft": LockEntry("copyleft", SemVer.parse("3.0.0"), "lang",
                              "file://copyleft.nupkg", "c" * 64,
                              options={"license": "GPL-3.0-only"}),
    })
    lock.save(td)
    return td


class TestSbom(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = _project(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def _doc(self):
        manifest = NoviumManifest.load(self.td)
        return build_sbom(manifest, Lockfile.load(self.td), tool_version="1.1.0")

    def test_serial_is_deterministic_urn(self):
        self.assertTrue(self._doc()["serialNumber"].startswith("urn:uuid:"))
        self.assertEqual(self._doc()["serialNumber"], self._doc()["serialNumber"])
        self.assertEqual(serial_number("x"), serial_number("x"))
        self.assertNotEqual(serial_number("x"), serial_number("y"))

    def test_components_and_hashes(self):
        comps = {c["name"]: c for c in self._doc()["components"]}
        self.assertEqual(set(comps), {"acme", "lib", "copyleft"})
        self.assertEqual(comps["acme"]["hashes"], [{"alg": "SHA-256", "content": "a" * 64}])
        self.assertEqual(comps["acme"]["purl"], "pkg:novium/lang/acme@1.0.0")
        self.assertEqual(comps["acme"]["licenses"], [{"license": {"name": "Apache-2.0"}}])
        self.assertNotIn("licenses", comps["lib"])

    def test_dependency_graph(self):
        deps = {d["ref"]: d["dependsOn"] for d in self._doc()["dependencies"]}
        self.assertEqual(deps["app"], ["acme", "copyleft"])  # root -> top-level only
        self.assertEqual(deps["acme"], ["lib"])              # acme -> lib
        self.assertNotIn("lib", deps)                        # leaf has no edge

    def test_byte_reproducible(self):
        a = json.dumps(self._doc(), sort_keys=True)
        b = json.dumps(self._doc(), sort_keys=True)
        self.assertEqual(a, b)

    def test_spdx_document(self):
        manifest = NoviumManifest.load(self.td)
        doc = build_spdx(manifest, Lockfile.load(self.td), tool_version="1.1.0")
        self.assertEqual(doc["spdxVersion"], "SPDX-2.3")
        self.assertEqual(doc["SPDXID"], "SPDXRef-DOCUMENT")
        self.assertTrue(doc["documentNamespace"].startswith("urn:uuid:"))
        pkgs = {p["name"]: p for p in doc["packages"]}
        self.assertEqual(set(pkgs), {"app", "acme", "lib", "copyleft"})
        self.assertEqual(pkgs["acme"]["checksums"],
                         [{"algorithm": "SHA256", "checksumValue": "a" * 64}])
        self.assertEqual(pkgs["acme"]["licenseDeclared"], "Apache-2.0")
        self.assertEqual(pkgs["lib"]["licenseDeclared"], "NOASSERTION")
        rels = {(r["spdxElementId"], r["relationshipType"], r["relatedSpdxElement"])
                for r in doc["relationships"]}
        self.assertIn(("SPDXRef-DOCUMENT", "DESCRIBES", "SPDXRef-Package-app"), rels)
        self.assertIn(("SPDXRef-Package-acme", "DEPENDS_ON", "SPDXRef-Package-lib"), rels)
        self.assertIn(("SPDXRef-Package-app", "DEPENDS_ON", "SPDXRef-Package-copyleft"), rels)
        self.assertEqual(doc, build_spdx(manifest, Lockfile.load(self.td), tool_version="1.1.0"))

    def test_license_report_marks_unknown(self):
        rows = license_report(NoviumManifest.load(self.td), Lockfile.load(self.td))
        by_name = {r["name"]: r for r in rows}
        self.assertTrue(by_name["app"]["root"])
        self.assertEqual(by_name["app"]["license"], "MIT")
        self.assertEqual(by_name["acme"]["license"], "Apache-2.0")
        self.assertEqual(by_name["lib"]["license"], "UNKNOWN")


class TestSbomCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = _project(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def test_sbom_to_stdout_and_file(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(["sbom", "--path", str(self.td)]), 0)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["bomFormat"], "CycloneDX")

        out = self.td / "bom" / "sbom.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["sbom", "--path", str(self.td),
                                   "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["specVersion"], "1.5")

    def test_sbom_spdx_format(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(["sbom", "--path", str(self.td), "--format", "spdx"]), 0)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["spdxVersion"], "SPDX-2.3")

    def test_sbom_workspace_aggregate(self):
        ws = self.td / "ws"
        (ws / "one").mkdir(parents=True)
        (ws / "two").mkdir(parents=True)
        (ws / "novium.workspace.json").write_text(json.dumps(
            {"workspace": "demo", "members": {
                "one": {"path": "one", "version": "1.0.0"},
                "two": {"path": "two", "version": "1.0.0"},
            }}), encoding="utf-8")
        for member in ("one", "two"):
            _project(ws / member)
            manifest = json.loads((ws / member / "novium.json").read_text(encoding="utf-8"))
            manifest["name"] = member
            (ws / member / "novium.json").write_text(json.dumps(manifest), encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(["sbom", "--path", str(ws), "--workspace"]), 0)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["metadata"]["component"]["name"], "demo")
        refs = {c["bom-ref"] for c in doc["components"]}
        self.assertTrue({"one", "two", "acme", "lib", "copyleft"} <= refs)
        root_deps = next(d["dependsOn"] for d in doc["dependencies"] if d["ref"] == "demo")
        self.assertEqual(root_deps, ["one", "two"])

    def test_licenses_json_and_strict(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(["licenses", "--path", str(self.td), "--json"]), 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["unknown"], 1)

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["licenses", "--path", str(self.td), "--strict"]), 1)

    def test_deny_policy_flags_copyleft(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["licenses", "--path", str(self.td), "--deny", "GPL-3.0-only"])
        self.assertEqual(rc, 1)
        self.assertIn("copyleft", buf.getvalue())
        self.assertIn("denied license", buf.getvalue())

    def test_allow_policy_flags_unlisted_and_unknown(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["licenses", "--path", str(self.td),
                       "--allow", "MIT,Apache-2.0", "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        flagged = {v["name"] for v in payload["violations"]}
        self.assertEqual(flagged, {"copyleft", "lib"})

    def test_policy_clean_when_all_allowed(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = main(["licenses", "--path", str(self.td),
                       "--allow", "MIT,Apache-2.0,GPL-3.0-only",
                       "--deny", "AGPL-3.0-only"])
        # `lib` is UNKNOWN -> not on the allow-list, so it still fails here.
        self.assertEqual(rc, 1)


class TestLicensePolicyUnit(unittest.TestCase):
    def test_tokens_and_unknown(self):
        rows = [
            {"name": "a", "version": "1", "license": "MIT OR Apache-2.0", "root": False},
            {"name": "b", "version": "1", "license": "UNKNOWN", "root": False},
        ]
        self.assertEqual([v["name"] for v in evaluate_license_policy(rows, deny=["apache-2.0"])],
                         ["a"])
        # UNKNOWN is only flagged when an allow-list is supplied.
        self.assertEqual([v["name"] for v in evaluate_license_policy(rows)], [])
        self.assertEqual({v["name"] for v in evaluate_license_policy(rows, allow=["mit"])},
                         {"b"})


if __name__ == "__main__":
    unittest.main()
