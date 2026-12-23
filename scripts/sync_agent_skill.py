#!/usr/bin/env python3
"""Mirror the Novium Agent Skill checkout into the bundled NUPM registry.

Reads the sibling checkout (default ``../Novium Agent skill``), copies the
package payload into ``registry/packages/novium_agent_skill/<version>/`` and
regenerates ``registry/registry.json`` + ``registry/pkgs/<name>-<version>.nupkg``
via ``scripts/gen_registry.py``.

Usage::

    python scripts/sync_agent_skill.py
    python scripts/sync_agent_skill.py --skill-dir "C:/path/to/Novium Agent skill"
    python scripts/sync_agent_skill.py --no-registry   # copy payload only
    python scripts/sync_agent_skill.py --check         # + verify source == package == archive
    python scripts/sync_agent_skill.py --check-package # archive/registry self-check only (CI)

Stdlib only, deterministic output.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_SKILL_DIR = ROOT.parent / "Novium Agent skill"
DEST_ROOT = ROOT / "registry" / "packages"
REGISTRY_ROOT = ROOT / "registry"
PACKAGE_NAME = "novium_agent_skill"
PROTOCOL = "agent-skills"
OPTIONS_FILE = "registry-options.json"

#: Payload needed to install + activate the skill in a consuming project.
INCLUDE_DIRS = (".skill", "bin", ".claude-plugin")
INCLUDE_FILES = ("novium.json", "README.md", "CHANGELOG.md", "RELEASE_NOTES.md", "LICENSE")
IGNORE_PATTERNS = ("__pycache__", "*.pyc", "*.pyo", "skill_report.json",
                   "stress_report.json", "prompt_cache.json", "node_modules")


def _ignored(parts: tuple[str, ...]) -> bool:
    return any(
        any(fnmatch.fnmatch(part, pattern) for pattern in IGNORE_PATTERNS)
        for part in parts
    )


def canonical_bytes(data: bytes) -> bytes:
    """Normalize text payload line endings to LF; leave binaries untouched.

    The archive is committed as a binary blob, so it must not depend on the
    checkout's core.autocrlf setting; Git stores text as LF in the index.
    """
    if b"\x00" in data:
        return data
    return data.replace(b"\r\n", b"\n")


def _options_bytes() -> bytes:
    # Agent Skills folder package: not an MCP server, so NUPM records it in
    # .novium/skills/ + activates it instead of advertising an MCP entry.
    return (json.dumps({"protocol": PROTOCOL}, indent=2) + "\n").encode("utf-8")


def source_payload(skill_dir: Path) -> dict[str, bytes]:
    """Return the deterministic ``{posix_relpath: bytes}`` payload of a checkout."""
    files: dict[str, bytes] = {}
    for name in INCLUDE_DIRS:
        src = skill_dir / name
        if not src.is_dir():
            continue
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(skill_dir)
            if _ignored(rel.parts):
                continue
            files[rel.as_posix()] = canonical_bytes(path.read_bytes())
    for name in INCLUDE_FILES:
        src = skill_dir / name
        if src.is_file():
            files[name] = canonical_bytes(src.read_bytes())
    return files


def package_payload(pkg_dir: Path) -> dict[str, bytes]:
    """Return ``{posix_relpath: bytes}`` for an existing package directory."""
    if not pkg_dir.is_dir():
        return {}
    return {
        path.relative_to(pkg_dir).as_posix(): canonical_bytes(path.read_bytes())
        for path in sorted(pkg_dir.rglob("*"))
        if path.is_file()
    }


def _diff_payloads(expected: dict[str, bytes], actual: dict[str, bytes],
                   *, left: str, right: str) -> list[str]:
    errors: list[str] = []
    for rel in sorted(set(expected) | set(actual)):
        if rel not in actual:
            errors.append(f"missing from {right}: {rel}")
        elif rel not in expected:
            errors.append(f"extra in {right}: {rel}")
        elif expected[rel] != actual[rel]:
            errors.append(f"content mismatch: {rel} ({left} != {right})")
    return errors


def copy_payload(skill_dir: Path, dest: Path, version: str) -> None:
    files = source_payload(skill_dir)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (dest / OPTIONS_FILE).write_bytes(_options_bytes())
    print(f"synced Novium Agent Skill {version} -> {dest}")


def verify_source_payload(skill_dir: Path, dest: Path) -> list[str]:
    expected = dict(source_payload(skill_dir))
    expected[OPTIONS_FILE] = _options_bytes()
    return _diff_payloads(expected, package_payload(dest),
                          left="skill checkout", right="package dir")


def verify_package_archive(pkg_dir: Path, name: str, version: str) -> list[str]:
    """Verify registry index, archive checksum, and archive contents for a version."""
    errors: list[str] = []
    index_path = REGISTRY_ROOT / "registry.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"cannot read registry index: {exc}"]
    entry = ((index.get("packages") or {}).get(name) or {}).get(version)
    if not isinstance(entry, dict):
        return [f"registry.json has no {name} {version} entry"]
    if entry.get("kind") != "skill":
        errors.append(f"registry entry kind is {entry.get('kind')!r}, expected 'skill'")
    if entry.get("protocol") != PROTOCOL:
        errors.append(f"registry entry protocol is {entry.get('protocol')!r}, "
                      f"expected {PROTOCOL!r}")
    if entry.get("version") != version:
        errors.append(f"registry entry version is {entry.get('version')!r}, "
                      f"expected {version!r}")
    archive = REGISTRY_ROOT / str(entry.get("url", ""))
    if not archive.is_file():
        return [*errors, f"registry archive missing: {archive}"]
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != entry.get("sha256"):
        errors.append(f"archive sha256 mismatch: {digest} != {entry.get('sha256')}")
    expected = package_payload(pkg_dir)
    if not expected:
        return [*errors, f"package directory missing or empty: {pkg_dir}"]
    try:
        with zipfile.ZipFile(archive) as zf:
            actual = {
                info.filename: canonical_bytes(zf.read(info))
                for info in zf.infolist()
                if not info.is_dir()
            }
    except zipfile.BadZipFile as exc:
        return [*errors, f"archive is not a valid zip: {exc}"]
    errors.extend(_diff_payloads(expected, actual,
                                 left="package dir", right="archive"))
    return errors


def check_package(name: str = PACKAGE_NAME) -> list[str]:
    """Self-check standalone: package dir == archive == registry entry."""
    pkg_root = DEST_ROOT / name
    versions = sorted(p.name for p in pkg_root.iterdir()
                      if p.is_dir()) if pkg_root.is_dir() else []
    if not versions:
        return [f"no bundled package versions under {pkg_root}"]
    errors: list[str] = []
    for version in versions:
        errors.extend(
            f"{name}@{version}: {msg}"
            for msg in verify_package_archive(pkg_root / version, name, version)
        )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-dir", default=str(DEFAULT_SKILL_DIR))
    parser.add_argument("--no-registry", action="store_true",
                        help="copy payload only; do not regenerate registry.json")
    parser.add_argument("--check", action="store_true",
                        help="verify checkout == package dir == archive; write nothing")
    parser.add_argument("--check-package", action="store_true",
                        help="verify package dir == archive == registry entry (no checkout)")
    parser.add_argument("--package", default=PACKAGE_NAME,
                        help=f"bundled package name for --check-package (default: {PACKAGE_NAME})")
    args = parser.parse_args()

    if args.check_package:
        errors = check_package(args.package)
        if errors:
            print("skill package check FAILED:", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
            return 1
        print(f"OK skill package {args.package}: registry, archive and payload match")
        return 0

    skill_dir = Path(args.skill_dir).resolve()
    manifest = skill_dir / "novium.json"
    if not manifest.is_file():
        print(f"error: {manifest} not found (pass --skill-dir)", file=sys.stderr)
        return 1
    meta = json.loads(manifest.read_text(encoding="utf-8-sig"))
    name = str(meta.get("name", ""))
    version = str(meta.get("version", ""))
    if not name or not version:
        print("error: novium.json needs name and version", file=sys.stderr)
        return 1

    if args.check:
        errors = verify_source_payload(skill_dir, DEST_ROOT / name / version)
        errors.extend(verify_package_archive(DEST_ROOT / name / version, name, version))
        if errors:
            print(f"drift between {skill_dir} and bundled {name}@{version}:", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
            print("run: python scripts/sync_agent_skill.py", file=sys.stderr)
            return 1
        print(f"OK {name}@{version}: source checkout, package dir and archive match")
        return 0

    dest_root = DEST_ROOT / name
    if dest_root.is_dir():
        for stale in dest_root.iterdir():
            if stale.is_dir() and stale.name != version:
                shutil.rmtree(stale)
    copy_payload(skill_dir, dest_root / version, version)
    if not args.no_registry:
        sys.path.insert(0, str(HERE))
        import gen_registry
        return gen_registry.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
