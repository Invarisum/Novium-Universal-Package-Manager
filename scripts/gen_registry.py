#!/usr/bin/env python3
"""Regenerate the bundled offline registry (registry/registry.json + archives).

Reads the plain-text package sources under ``registry/packages/<name>/<version>/``
and rebuilds:

  * ``registry/pkgs/<name>-<version>.nupkg`` — deterministic ZIP archives
  * ``registry/registry.json`` — the index NUPM reads

The index uses absolute ``file://`` URLs for the archives because NUPM's
registry client resolves archive URLs relative to the *current working
directory*, not relative to the index. Re-run this script after moving or
cloning the checkout so the URLs point at the new location::

    python scripts/gen_registry.py

No third-party dependencies are used.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REGISTRY_DIR = HERE.parent / "registry"
SOURCES_DIR = REGISTRY_DIR / "packages"
PKGS_DIR = REGISTRY_DIR / "pkgs"
INDEX_FILE = REGISTRY_DIR / "registry.json"

# Fixed timestamp + sorted members + fixed permissions -> reproducible archives
# (so only the absolute file:// URLs change when the checkout moves).
ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
ZIP_MODE = 0o100644 & 0xFFFF


def build_archive(source_dir: Path, dest: Path) -> None:
    """Zip ``source_dir`` with paths relative to its root (NUPM's pack layout)."""
    files = sorted(p for p in source_dir.rglob("*") if p.is_file())
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file in files:
            info = zipfile.ZipInfo(
                file.relative_to(source_dir).as_posix(), date_time=ZIP_DATE_TIME
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ZIP_MODE << 16
            zf.writestr(info, file.read_bytes())


def _preserve_remote_entries(existing_index: dict[str, Any],
                             local_names: set[str]) -> dict[str, Any]:
    """Carry over index entries that have no local source (e.g. winget refs).

    Entries whose ``url`` is not a local ``pkgs/...`` path are assumed to
    reference externally hosted artifacts and are preserved so that
    re-running ``gen_registry.py`` does not drop them.
    """
    preserved: dict[str, Any] = {}
    for name, versions in (existing_index.get("packages") or {}).items():
        if name in local_names:
            continue
        kept_versions: dict[str, Any] = {}
        for ver, entry in (versions or {}).items():
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or entry.get("source") or "")
            if url and not url.startswith("pkgs/") and "://" not in url:
                continue  # local relative url without pkgs/ prefix -> skip
            kept_versions[ver] = entry
        if kept_versions:
            preserved[name] = kept_versions
    return preserved


def build_index(existing_index: dict[str, Any] | None = None) -> dict[str, Any]:
    index: dict[str, Any] = {
        "registry_version": "1.0",
        "name": "NUPM bundled offline registry",
        "packages": {},
    }
    local_names: set[str] = set()
    for manifest_file in sorted(SOURCES_DIR.glob("*/*/novium.json")):
        source_dir = manifest_file.parent
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        name = str(manifest["name"])
        version = str(manifest["version"])
        local_names.add(name)

        archive = PKGS_DIR / f"{name}-{version}.nupkg"
        build_archive(source_dir, archive)
        sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()

        options: dict[str, Any] = {
            "description": manifest.get("description", ""),
            "license": manifest.get("license", ""),
        }
        extra: dict[str, Any] = {}
        options_file = source_dir / "registry-options.json"
        if options_file.is_file():
            extra = json.loads(options_file.read_text(encoding="utf-8"))
            options.update(extra)

        entry: dict[str, Any] = {
            "name": name,
            "version": version,
            "kind": manifest.get("kind", "lang"),
            "description": manifest.get("description", ""),
            "url": f"pkgs/{archive.name}",
            "sha256": sha256,
            "dependencies": manifest.get("dependencies", {}),
            "c_dependencies": manifest.get("c_dependencies", []),
            "python_dependencies": manifest.get("python_dependencies", {}),
            "options": options,
            # Handlers read layout hints (include/library/symbols/...) from the
            # top level of the resolved node's options, not from a nested
            # "options" dict, so mirror them here as well.
            **extra,
        }
        index["packages"].setdefault(name, {})[version] = entry

    # Merge in remote entries (e.g. winget refs) that have no local source.
    if existing_index:
        for name, versions in _preserve_remote_entries(existing_index,
                                                       local_names).items():
            index["packages"].setdefault(name, {}).update(versions)
    return index


def main() -> int:
    PKGS_DIR.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] | None = None
    if INDEX_FILE.is_file():
        try:
            existing = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
    index = build_index(existing)
    INDEX_FILE.write_text(
        json.dumps(index, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    count = sum(len(versions) for versions in index["packages"].values())
    print(f"Wrote {INDEX_FILE}: {len(index['packages'])} package(s), {count} version(s).")
    print(f"Archives: {PKGS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
