#!/usr/bin/env python3
"""Fetch ALL winget packages from winget-pkgs git repository.

Uses the GitHub API to discover all packages (one API call), then fetches
installer manifests in parallel. No rate limit concerns since we only make
one API call for discovery.

Usage:
    python scripts/winget_fetch_all.py --registry registry/registry.json [--limit N]
"""

from __future__ import annotations

import json
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

RAW_BASE = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master"
API_BASE = "https://api.github.com/repos/microsoft/winget-pkgs"

socket.setdefaulttimeout(15)


def _fetch_text(url: str, *, timeout: float = 10) -> str | None:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except Exception:
        return None


def _parse_installer_manifest(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {"installers": []}
    current: dict[str, str] | None = None
    installer_indent: int | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        m = re.match(r"^-\s+([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if installer_indent is None:
                installer_indent = indent
            if indent <= installer_indent:
                current = {}
                result["installers"].append(current)
            if key in ("Architecture", "Scope", "InstallerUrl",
                       "InstallerSha256", "InstallerType") and current is not None:
                current[key] = val
            continue

        if current is not None and installer_indent is not None \
                and indent > installer_indent:
            m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
            if m:
                key, val = m.group(1), m.group(2).strip().strip('"')
                if key in ("Architecture", "Scope", "InstallerUrl",
                           "InstallerSha256", "InstallerType"):
                    current[key] = val
            continue

        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key == "Installers":
                current = None
                installer_indent = indent
            current = None
    return result


def _parse_main_manifest(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key in ("PackageIdentifier", "PackageVersion", "Publisher",
                       "License", "ShortDescription"):
                result[key] = val
    return result


def _pick_best_installer(installers: list[dict[str, str]]) -> dict[str, str] | None:
    if not installers:
        return None

    def score(inst: dict[str, str]) -> tuple[int, int]:
        arch = inst.get("Architecture", "").lower()
        itype = inst.get("InstallerType", "").lower()
        s = 0
        if arch == "x64":
            s += 10
        elif arch == "arm64":
            s += 5
        if itype == "exe":
            s += 5
        elif itype == "msi":
            s += 4
        return s, len(inst.get("InstallerUrl", ""))

    return max(installers, key=score)


def discover_packages() -> list[tuple[str, str, str]]:
    """Discover all packages from winget-pkgs git tree via GitHub API."""
    import urllib.request

    url = f"{API_BASE}/git/trees/master?recursive=1"
    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"Failed to fetch tree: {exc}")
        return []

    tree = data.get("tree", [])
    packages: set[tuple[str, str, str]] = set()
    for obj in tree:
        path = obj.get("path", "")
        if not path.endswith(".installer.yaml"):
            continue
        parts = path.split("/")
        if len(parts) != 6:
            continue
        _, letter, publisher, package, version, _ = parts
        packages.add((publisher, package, version))

    return sorted(packages)


def fetch_package(winget_pkgs_dir: str, publisher: str, package: str,
                  version: str) -> dict[str, Any] | None:
    letter = publisher[0].lower()
    base = f"{RAW_BASE}/manifests/{letter}/{publisher}/{package}/{version}"
    main_url = f"{base}/{publisher}.{package}.yaml"
    inst_url = f"{base}/{publisher}.{package}.installer.yaml"

    import urllib.request

    main_text = _fetch_text(main_url)
    inst_text = _fetch_text(inst_url)
    if main_text is None or inst_text is None:
        return None

    main = _parse_main_manifest(main_text)
    inst = _parse_installer_manifest(inst_text)
    installer = _pick_best_installer(inst.get("installers", []))
    if not installer or not installer.get("InstallerUrl"):
        return None

    name = main.get("PackageIdentifier") or f"{publisher}.{package}"
    ver = main.get("PackageVersion") or version
    return {
        "name": name,
        "version": ver,
        "kind": "winget",
        "publisher": main.get("Publisher", publisher),
        "description": main.get("ShortDescription", ""),
        "license": main.get("License", ""),
        "url": installer["InstallerUrl"],
        "sha256": installer.get("InstallerSha256", ""),
        "winget_arch": installer.get("Architecture", "x64"),
        "winget_type": installer.get("InstallerType", "exe"),
        "winget_id": package,
        "winget_publisher": publisher,
        "options": {
            "description": main.get("ShortDescription", ""),
            "license": main.get("License", ""),
            "source": "winget-pkgs",
        },
        "dependencies": {},
    }


def _fetch_one(publisher: str, package: str, version: str) -> dict[str, Any] | None:
    entry = fetch_package("", publisher, package, version)
    if entry:
        print("  OK  %s/%s@%s -> %s" % (
            publisher, package, entry["version"],
            entry["url"][:70]))
    else:
        print("  SKIP %s/%s@%s" % (publisher, package, version))
    return entry


def merge_into_index(index_path: Path, entries: list[dict[str, Any]]) -> None:
    doc = json.loads(index_path.read_text(encoding="utf-8"))
    packages: dict[str, Any] = doc.setdefault("packages", {})
    added = skipped = 0
    for entry in entries:
        name = entry["name"]
        version = entry["version"]
        versions = packages.setdefault(name, {})
        if version in versions:
            skipped += 1
            continue
        versions[version] = entry
        added += 1
    index_path.write_text(
        json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"merged {added} new, {skipped} already present")
    print(f"total: {len(packages)} packages, "
          f"{sum(len(v) for v in packages.values())} versions")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default="registry/registry.json",
                        help="path to registry.json to merge into")
    parser.add_argument("--jobs", type=int, default=20,
                        help="parallel fetch jobs (default 20)")
    parser.add_argument("--limit", type=int, default=0,
                        help="max number of packages to fetch (0 = all)")
    args = parser.parse_args(argv)

    index_path = Path(args.registry)
    if not index_path.is_absolute():
        index_path = Path(__file__).resolve().parent.parent / index_path

    print("discovering packages from winget-pkgs...")
    packages = discover_packages()
    print(f"found {len(packages)} package versions")

    # Deduplicate by (publisher, package) keeping latest version
    seen: set[tuple[str, str]] = set()
    unique_packages: list[tuple[str, str, str]] = []
    for pub, pkg, ver in sorted(packages, key=lambda x: (x[0], x[1], x[2])):
        key = (pub, pkg)
        if key not in seen:
            seen.add(key)
            unique_packages.append((pub, pkg, ver))

    print(f"unique packages: {len(unique_packages)}")

    if args.limit > 0:
        unique_packages = unique_packages[:args.limit]
        print(f"limiting to {args.limit} packages")

    entries: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        future_to_pkg = {
            pool.submit(fetch_package, "", pub, pkg, ver): (pub, pkg, ver)
            for pub, pkg, ver in unique_packages
        }
        for i, future in enumerate(as_completed(future_to_pkg), 1):
            entry = future.result()
            if entry:
                entries.append(entry)
            if i % 50 == 0 or i == len(unique_packages):
                print(f"progress: {i}/{len(unique_packages)} fetched, "
                      f"{len(entries)} succeeded")

    print(f"\n{len(entries)} entries ready for the index")
    merge_into_index(index_path, entries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
