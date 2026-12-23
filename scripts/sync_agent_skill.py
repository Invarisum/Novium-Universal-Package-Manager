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

Stdlib only, deterministic output.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_SKILL_DIR = ROOT.parent / "Novium Agent skill"
DEST_ROOT = ROOT / "registry" / "packages"

#: Payload needed to install + activate the skill in a consuming project.
INCLUDE_DIRS = (".skill", "bin", ".claude-plugin")
INCLUDE_FILES = ("novium.json", "README.md", "CHANGELOG.md", "RELEASE_NOTES.md", "LICENSE")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "skill_report.json",
                                "stress_report.json", "prompt_cache.json", "node_modules")


def copy_payload(skill_dir: Path, dest: Path, version: str) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for name in INCLUDE_DIRS:
        src = skill_dir / name
        if src.is_dir():
            shutil.copytree(src, dest / name, ignore=IGNORE)
    for name in INCLUDE_FILES:
        src = skill_dir / name
        if src.is_file():
            shutil.copy2(src, dest / name)
    # Agent Skills folder package: not an MCP server, so NUPM records it in
    # .novium/skills/ + activates it instead of advertising an MCP entry.
    (dest / "registry-options.json").write_text(
        json.dumps({"protocol": "agent-skills"}, indent=2) + "\n", encoding="utf-8")
    print(f"synced Novium Agent Skill {version} -> {dest}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-dir", default=str(DEFAULT_SKILL_DIR))
    parser.add_argument("--no-registry", action="store_true",
                        help="copy payload only; do not regenerate registry.json")
    args = parser.parse_args()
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
    dest_root = DEST_ROOT / name
    if dest_root.is_dir():
        for stale in dest_root.iterdir():
            if stale.is_dir() and stale.name != version:
                shutil.rmtree(stale)
    copy_payload(skill_dir, dest_root / version, version)
    if not args.no_registry:
        sys.path.insert(0, str(HERE))
        import gen_registry  # noqa: PLC0415
        return gen_registry.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
