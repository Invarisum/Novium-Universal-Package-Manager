#!/usr/bin/env python3
"""Prepare the stable v1.4 release: bump every version carrier to 1.4-l2.

Run this once, right before tagging the stable release (the release
workflow validates tag ``v1.4-l2`` against pyproject ``1.4-l2``):

    python scripts/prepare_stable.py [--version 1.4-l2] [--commit]

Bumps: pyproject.toml, pixi.toml, nupm/__init__.py (both __version__ and
the no-metadata fallback), novium-upm.py (--version fallback), novium.json,
scripts/windows_installer.py (SETUP_VERSION) and scripts/make_demo_gif.py.
Refuses to run when the working
tree is dirty unless ``--allow-dirty`` is given, and verifies the tag
target with scripts/check_release_version.py.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _replace(path: Path, pattern: str, replacement: str) -> bool:
    text = path.read_text(encoding="utf-8")
    new = re.sub(pattern, replacement, text, count=1)
    if new == text:
        return False
    path.write_text(new, encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="1.4-l2",
                        help="stable version to bump to (default: 1.4-l2)")
    parser.add_argument("--commit", action="store_true",
                        help="commit the bump with a release message")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run even with a dirty working tree")
    args = parser.parse_args(argv)

    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    if dirty and not args.allow_dirty:
        print("working tree is dirty; commit or stash first "
              "(or pass --allow-dirty)", file=sys.stderr)
        return 2

    version = args.version
    # Packaging metadata (pyproject/pixi) must be PEP 440 valid: the latest
    # channel ``1.4-l2`` is expressed as the local version ``1.4+l2`` there.
    pep440_version = re.sub(r"-l(\d+)$", r"+l\1", version)
    changes: list[str] = []

    pp = ROOT / "pyproject.toml"
    if _replace(pp, r'(?m)^version = "[^"]+"', f'version = "{pep440_version}"'):
        changes.append("pyproject.toml")

    pixi = ROOT / "pixi.toml"
    if _replace(pixi, r'(?m)^version = "[^"]+"', f'version = "{pep440_version}"'):
        changes.append("pixi.toml")

    init = ROOT / "nupm" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    new = re.sub(r'(?m)^(__version__\s*=\s*")[^"]+(")',
                 rf"\g<1>{version}\g<2>", text, count=1)
    new = re.sub(r'(?m)^(_FALLBACK_VERSION\s*=\s*")[^"]+(")',
                 rf"\g<1>{version}\g<2>", new, count=1)
    if new != text:
        init.write_text(new, encoding="utf-8")
        changes.append("nupm/__init__.py")

    upm = ROOT / "novium-upm.py"
    if _replace(upm, r'(?m)^(\s*version\s*=\s*")[^"]+(")',
                rf"\g<1>{version}\g<2>"):
        changes.append("novium-upm.py")

    m = ROOT / "novium.json"
    text = m.read_text(encoding="utf-8")
    new = re.sub(r'(?m)^(\s*"version"\s*:\s*")[^"]+(")',
                 rf"\g<1>{version}\g<2>", text, count=1)
    if new != text:
        m.write_text(new, encoding="utf-8")
        changes.append("novium.json")

    wi = ROOT / "scripts" / "windows_installer.py"
    if _replace(wi, r'(?m)^(SETUP_VERSION\s*=\s*")[^"]+(")',
                rf"\g<1>{version}\g<2>"):
        changes.append("scripts/windows_installer.py")

    gif = ROOT / "scripts" / "make_demo_gif.py"
    if _replace(gif, r'(?m)^(\s*"Novium Package Manager v)[^"]+(",)',
                rf"\g<1>{version}\g<2>"):
        changes.append("scripts/make_demo_gif.py")

    if not changes:
        print(f"nothing to bump: every carrier already says {version}")
        return 0

    print(f"bumped to {version}: {', '.join(changes)}")

    check = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_release_version.py"),
         f"v{version}", pep440_version],
        capture_output=True, text=True, cwd=ROOT)
    if check.returncode != 0:
        print(check.stdout + check.stderr, file=sys.stderr)
        return 1
    print(f"tag validation: v{version} <-> {version} OK")

    if args.commit:
        subprocess.run(["git", "add", *changes], cwd=ROOT, check=True)
        subprocess.run(
            ["git", "commit", "--no-gpg-sign", "-m",
             f"release: v{version}"],
            cwd=ROOT, check=True)
        print(f"committed. Next: git tag v{version} && git push origin main v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
