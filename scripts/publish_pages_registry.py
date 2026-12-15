#!/usr/bin/env python3
"""Publish the bundled registry as a static GitHub Pages site.

Transforms ``registry/registry.json`` into a hosted index whose package
URLs are absolute (``<pages-base>/pkgs/<file>.nupkg``), copies the package
archives next to it, and writes a small landing page. The output directory
is what ``actions/upload-pages-artifact`` deploys, after which the registry
is consumable over HTTPS with no server to run::

    nupm --registry https://<owner>.github.io/<repo>/registry.json search

Stdlib-only and deterministic (sorted keys, no timestamps), so re-publishing
an unchanged registry produces byte-identical output.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = ROOT / "registry" / "registry.json"


def pages_base_url() -> str:
    """Default Pages base URL derived from [project.urls] Homepage."""
    override = os.environ.get("NOVIUM_PAGES_BASE_URL", "").strip().rstrip("/")
    if override:
        return override
    try:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'(?m)^\s*Homepage\s*=\s*"https://github\.com/([^/]+)/([^"/]+)"', text)
        if match:
            owner, repo = match.group(1).lower(), match.group(2)
            return f"https://{owner}.github.io/{repo}"
    except OSError:
        pass
    return "https://invarisum.github.io/Novium-Universal-Package-Manager"


def _is_absolute_url(url: str) -> bool:
    return "://" in url or url.startswith("/") or url.startswith("file:")


def rewrite_entry_url(url: str, base: str) -> str:
    """Rewrite a registry-relative package URL to its hosted absolute form."""
    if not url or _is_absolute_url(url):
        return url
    rel = url.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    return f"{base}/{rel.lstrip('/')}"


def build_site(registry_path: Path, out_dir: Path, base_url: str) -> dict[str, Any]:
    """Build the static site; returns a summary dict for logging/tests."""
    doc = json.loads(registry_path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("packages"), dict):
        raise ValueError(f"{registry_path}: expected an object with a 'packages' map")
    registry_dir = registry_path.parent
    packages: dict[str, Any] = doc["packages"]

    copied: list[str] = []
    missing: list[str] = []
    for _name, versions in sorted(packages.items()):
        if not isinstance(versions, dict):
            continue
        for _ver, entry in sorted(versions.items()):
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or entry.get("source") or "")
            if not url:
                continue
            entry["url"] = rewrite_entry_url(url, base_url)
            if "source" in entry:
                entry["source"] = rewrite_entry_url(str(entry["source"]), base_url)
            if _is_absolute_url(url):
                continue
            rel = url.replace("\\", "/")
            while rel.startswith("./"):
                rel = rel[2:]
            src = registry_dir / rel
            dest = out_dir / rel
            if src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                copied.append(rel)
            else:
                missing.append(rel)

    out_dir.mkdir(parents=True, exist_ok=True)
    index = dict(doc)
    index["packages"] = packages
    (out_dir / "registry.json").write_text(
        json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out_dir / "index.html").write_text(
        _landing_html(packages, base_url), encoding="utf-8")
    return {"packages": len(packages), "copied": copied, "missing": missing,
            "base_url": base_url}


def _landing_html(packages: dict[str, Any], base_url: str) -> str:
    rows = []
    for name in sorted(packages):
        versions = packages.get(name)
        vers = ", ".join(sorted(versions)) if isinstance(versions, dict) else ""
        rows.append(f"<li><code>{html.escape(name)}</code> — {html.escape(vers)}</li>")
    registry_url = f"{base_url}/registry.json"
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Novium Universal Package Manager — static registry</title></head><body>"
        "<h1>Novium Universal Package Manager</h1>"
        "<p>Static package registry for <code>nupm</code>.</p>"
        f"<p>Registry index: <a href=\"{html.escape(registry_url)}\">{html.escape(registry_url)}</a></p>"
        "<pre>nupm --registry " + html.escape(registry_url) + " search</pre>"
        "<ul>" + "".join(rows) + "</ul>"
        "</body></html>\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY),
                        help="source registry.json (default: registry/registry.json)")
    parser.add_argument("--out", default="site", help="output directory")
    parser.add_argument("--base-url", default="",
                        help="Pages base URL (default: derived from pyproject Homepage)")
    args = parser.parse_args(argv)
    try:
        summary = build_site(Path(args.registry), Path(args.out),
                             args.base_url or pages_base_url())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"published {summary['packages']} package(s) to {args.out} "
          f"({len(summary['copied'])} archives copied, "
          f"{len(summary['missing'])} missing) at {summary['base_url']}")
    for rel in summary["missing"]:
        print(f"warn: referenced package file not found: {rel}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
