"""Software Bill of Materials (CycloneDX 1.5) and license inventory for NUPM.

Both views are derived from the deterministic lockfile, so an unchanged project
yields a byte-identical SBOM: the serial number is a deterministic hash of the
pins (not a random UUID) and no wall-clock timestamp is emitted unless one is
explicitly requested. This makes SBOMs safe to commit and diff.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from .lockfile import Lockfile
from .manifest import NoviumManifest

#: CycloneDX specification version emitted by :func:`build_sbom`.
SPEC_VERSION = "1.5"

_HEX = set("0123456789abcdefABCDEF")


def _bom_ref(name: str) -> str:
    """Strip a ``kind:`` prefix so refs line up with lockfile dependency maps."""
    return name.split(":", 1)[-1]


def serial_number(seed: str) -> str:
    """Deterministic ``urn:uuid`` derived from ``seed`` (reproducible builds)."""
    h = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return f"urn:uuid:{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def _looks_sha256(value: str) -> bool:
    return len(value) == 64 and set(value) <= _HEX


def _component(name: str, entry: Any) -> dict[str, Any]:
    ref = _bom_ref(name)
    comp: dict[str, Any] = {
        "type": "library",
        "bom-ref": ref,
        "name": ref,
        "version": str(entry.version),
        "properties": [
            {"name": "novium:kind", "value": entry.kind},
            {"name": "novium:source", "value": entry.source or "local"},
        ],
    }
    if entry.checksum and _looks_sha256(entry.checksum):
        comp["hashes"] = [{"alg": "SHA-256", "content": entry.checksum.lower()}]
        comp["purl"] = f"pkg:novium/{entry.kind}/{ref}@{entry.version}"
    license_name = (entry.options or {}).get("license")
    if license_name:
        comp["licenses"] = [{"license": {"name": str(license_name)}}]
    return comp


def build_sbom(manifest: NoviumManifest, lock: Lockfile, *,
               tool_version: str = "", timestamp: str = "") -> dict[str, Any]:
    """Build a CycloneDX 1.5 document for ``manifest`` pinned by ``lock``."""
    components: list[dict[str, Any]] = []
    dependencies: list[dict[str, Any]] = []
    referenced: set[str] = set()

    for name, entry in sorted(lock.packages.items()):
        components.append(_component(name, entry))
        depends_on = sorted({_bom_ref(d) for d in (entry.dependencies or {})})
        referenced |= set(depends_on)
        if depends_on:
            dependencies.append({"ref": _bom_ref(name), "dependsOn": depends_on})

    root_ref = _bom_ref(manifest.name)
    root: dict[str, Any] = {
        "type": "application",
        "bom-ref": root_ref,
        "name": manifest.name,
        "version": str(manifest.version),
        "properties": [{"name": "novium:kind", "value": manifest.kind}],
    }
    if manifest.license:
        root["licenses"] = [{"license": {"name": manifest.license}}]

    all_refs = {c["bom-ref"] for c in components}
    top_level = sorted(all_refs - referenced)
    dependencies.insert(0, {"ref": root_ref, "dependsOn": top_level})

    metadata: dict[str, Any] = {
        "tools": [{"vendor": "Novium", "name": "nupm", "version": tool_version}],
        "component": root,
    }
    if timestamp:
        metadata["timestamp"] = timestamp

    seed = f"{manifest.name}@{manifest.version}:{lock.compute_content_hash()}"
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "version": 1,
        "serialNumber": serial_number(seed),
        "metadata": metadata,
        "components": components,
        "dependencies": dependencies,
    }


def license_report(manifest: NoviumManifest, lock: Lockfile | None) -> list[dict[str, Any]]:
    """One row per component (root first), with ``UNKNOWN`` when undeclared."""
    rows: list[dict[str, Any]] = [{
        "name": manifest.name,
        "version": str(manifest.version),
        "kind": manifest.kind,
        "license": manifest.license or "UNKNOWN",
        "source": "manifest",
        "root": True,
    }]
    if lock:
        for name, entry in sorted(lock.packages.items()):
            declared = (entry.options or {}).get("license")
            rows.append({
                "name": _bom_ref(name),
                "version": str(entry.version),
                "kind": entry.kind,
                "license": str(declared) if declared else "UNKNOWN",
                "source": entry.source or "local",
                "root": False,
            })
    return rows


_TOKEN_RE = re.compile(r"[A-Za-z0-9.+-]+")


def _license_tokens(expression: str) -> set[str]:
    """Lowercased SPDX-ish identifiers from an expression (``A OR B`` → {a,b})."""
    if expression.strip().upper() == "UNKNOWN":
        return set()
    return {t.lower() for t in _TOKEN_RE.findall(expression)}


def evaluate_license_policy(rows: list[dict[str, Any]], *,
                            allow: list[str] | None = None,
                            deny: list[str] | None = None) -> list[dict[str, Any]]:
    """Return policy violations: any denied license, or (when an allow-list is
    given) any license not on it. ``UNKNOWN`` counts as not-allowed when an
    allow-list is set, but is never flagged by a deny-list alone.
    """
    allow_set = {a.lower() for a in (allow or []) if a}
    deny_set = {d.lower() for d in (deny or []) if d}
    violations: list[dict[str, Any]] = []
    for row in rows:
        tokens = _license_tokens(str(row["license"]))
        denied = sorted(tokens & deny_set)
        if denied:
            violations.append({**row, "reason": f"denied license: {', '.join(denied)}"})
        elif allow_set and not (tokens & allow_set):
            shown = row["license"] if tokens else "UNKNOWN (not allowed)"
            violations.append({**row, "reason": f"license not allowed: {shown}"})
    return violations


# --- SPDX 2.3 ---------------------------------------------------------------

_SPDX_SAFE = re.compile(r"[^A-Za-z0-9.-]")
#: Fixed creation time keeps the document byte-reproducible by default.
_EPOCH = "1970-01-01T00:00:00Z"


def _spdx_id(name: str) -> str:
    return "SPDXRef-Package-" + _SPDX_SAFE.sub("-", _bom_ref(name))


def _spdx_package(manifest: NoviumManifest | None, name: str, version: str,
                  *, kind: str = "", source: str = "", checksum: str = "",
                  license_name: str = "") -> dict[str, Any]:
    pkg: dict[str, Any] = {
        "SPDXID": _spdx_id(name),
        "name": _bom_ref(name),
        "versionInfo": version,
        "downloadLocation": source or "NOASSERTION",
        "filesAnalyzed": False,
        "licenseConcluded": license_name or "NOASSERTION",
        "licenseDeclared": license_name or "NOASSERTION",
    }
    if checksum and _looks_sha256(checksum):
        pkg["checksums"] = [{"algorithm": "SHA256", "checksumValue": checksum.lower()}]
        pkg["externalRefs"] = [{
            "referenceCategory": "PACKAGE-MANAGER",
            "referenceType": "purl",
            "referenceLocator": f"pkg:novium/{kind or 'lang'}/{_bom_ref(name)}@{version}",
        }]
    return pkg


def build_spdx(manifest: NoviumManifest, lock: Lockfile, *,
               tool_version: str = "", timestamp: str = "") -> dict[str, Any]:
    """Build an SPDX 2.3 document for ``manifest`` pinned by ``lock``."""
    root_id = _spdx_id(manifest.name)
    packages: list[dict[str, Any]] = [
        _spdx_package(manifest, manifest.name, str(manifest.version),
                      kind=manifest.kind, license_name=manifest.license)]
    relationships: list[dict[str, str]] = [
        {"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES",
         "relatedSpdxElement": root_id},
    ]
    referenced: set[str] = set()
    for name, entry in sorted(lock.packages.items()):
        lic = (entry.options or {}).get("license")
        packages.append(_spdx_package(
            None, name, str(entry.version), kind=entry.kind,
            source=entry.source, checksum=entry.checksum,
            license_name=str(lic) if lic else ""))
        for dep in sorted(entry.dependencies or {}):
            relationships.append({
                "spdxElementId": _spdx_id(name),
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": _spdx_id(dep),
            })
            referenced.add(_bom_ref(dep))

    all_names = set(lock.packages)
    for ref in sorted(all_names - referenced):
        relationships.append({"spdxElementId": root_id, "relationshipType": "DEPENDS_ON",
                              "relatedSpdxElement": _spdx_id(ref)})

    seed = f"{manifest.name}@{manifest.version}:{lock.compute_content_hash()}"
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"{manifest.name}-{manifest.version}",
        "documentNamespace": serial_number(seed),
        "creationInfo": {
            "created": timestamp or _EPOCH,
            "creators": [f"Tool: nupm-{tool_version or 'unknown'}"],
        },
        "packages": packages,
        "relationships": relationships,
    }


# --- workspace aggregation --------------------------------------------------


def _merge_cyclonedx(docs: list[dict[str, Any]], label: str,
                     tool_version: str, timestamp: str) -> dict[str, Any]:
    components: dict[str, dict[str, Any]] = {}
    deps: dict[str, set[str]] = {}
    for doc in docs:
        for comp in doc["components"]:
            components.setdefault(comp["bom-ref"], comp)
        for edge in doc["dependencies"]:
            deps.setdefault(edge["ref"], set()).update(edge["dependsOn"])
    member_refs = []
    for doc in docs:
        root = dict(doc["metadata"]["component"])
        root["type"] = "application"
        components[root["bom-ref"]] = root
        member_refs.append(root["bom-ref"])

    ws_ref = _bom_ref(label)
    dependencies = [{"ref": ws_ref, "dependsOn": sorted(member_refs)}]
    dependencies += [{"ref": ref, "dependsOn": sorted(v)} for ref, v in sorted(deps.items())]
    metadata: dict[str, Any] = {
        "tools": [{"vendor": "Novium", "name": "nupm", "version": tool_version}],
        "component": {"type": "application", "bom-ref": ws_ref, "name": label,
                      "version": "workspace",
                      "properties": [{"name": "novium:kind", "value": "workspace"}]},
    }
    if timestamp:
        metadata["timestamp"] = timestamp
    seed = label + "|" + "|".join(d["serialNumber"] for d in docs)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "version": 1,
        "serialNumber": serial_number(seed),
        "metadata": metadata,
        "components": [components[k] for k in sorted(components)],
        "dependencies": dependencies,
    }


def _merge_spdx(docs: list[dict[str, Any]], label: str,
                tool_version: str, timestamp: str) -> dict[str, Any]:
    root_id = _spdx_id(label)
    packages: dict[str, dict[str, Any]] = {}
    relationships: dict[tuple[str, str, str], dict[str, str]] = {}
    member_ids = []
    for doc in docs:
        for pkg in doc["packages"]:
            packages.setdefault(pkg["SPDXID"], pkg)
        for rel in doc["relationships"]:
            key = (rel["spdxElementId"], rel["relationshipType"], rel["relatedSpdxElement"])
            relationships.setdefault(key, rel)
        member_ids.append(doc["packages"][0]["SPDXID"])

    packages[root_id] = _spdx_package(None, label, "workspace", kind="workspace")
    relationships[("SPDXRef-DOCUMENT", "DESCRIBES", root_id)] = {
        "spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES",
        "relatedSpdxElement": root_id}
    for mid in sorted(set(member_ids)):
        relationships[(root_id, "CONTAINS", mid)] = {
            "spdxElementId": root_id, "relationshipType": "CONTAINS",
            "relatedSpdxElement": mid}

    seed = label + "|" + "|".join(d["documentNamespace"] for d in docs)
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": label,
        "documentNamespace": serial_number(seed),
        "creationInfo": {
            "created": timestamp or _EPOCH,
            "creators": [f"Tool: nupm-{tool_version or 'unknown'}"],
        },
        "packages": [packages[k] for k in sorted(packages)],
        "relationships": [relationships[k] for k in sorted(relationships)],
    }


def build_workspace(items: list[tuple[NoviumManifest, Lockfile]], label: str,
                    fmt: str, *, tool_version: str = "",
                    timestamp: str = "") -> dict[str, Any]:
    """Aggregate per-member SBOMs into a single workspace document."""
    if fmt == "spdx":
        docs = [build_spdx(m, lk, tool_version=tool_version, timestamp=timestamp)
                for m, lk in items]
        return _merge_spdx(docs, label, tool_version, timestamp)
    docs = [build_sbom(m, lk, tool_version=tool_version, timestamp=timestamp)
            for m, lk in items]
    return _merge_cyclonedx(docs, label, tool_version, timestamp)
