#!/usr/bin/env python3
"""
NOVIUM HOOKS INSTALLER
Registers the Novium skill-system hooks in ~/.claude/settings.json:
- PreToolUse destructive-command guard (blocks rm -rf / DROP TABLE / force-push /
  Windows equivalents before they run; word-boundary, case-insensitive)
- Stop reminders (fail-open nudges - they do NOT block the stop)

Usage:
  python bin/install-hooks.py            # install (merges, dedupes by description)
  python bin/install-hooks.py --dry-run  # print what would be written, write nothing
"""
import argparse, json, sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SETTINGS = Path.home() / ".claude" / "settings.json"

# Word-boundary + case-insensitive patterns (re.I applied at match time).
DESTRUCTIVE_PATTERNS = [
    r"\brm\s+-(r|rf|fr)\b",             # rm -r, rm -rf
    r"\bdd\s+if=",                      # raw disk writes
    r"\bmkfs\b",
    r"\bdel\s+/[sqf]",                  # Windows del /s /q /f
    r"Remove-Item\b[^\n]*-Recurse",     # PowerShell recursive delete
    r"\bFormat-[A-Za-z]+\b",            # Format-Volume etc.
    r"\bgit\s+push\b[^\n]*(--force|-f)\b",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-[fd]",
    r"\bDROP\s+(TABLE|DATABASE)\b",
    r"force-push",
    r"\bchmod\s+(-R\s+)?777\b",
]

GUARD_PY = ("import re,sys; cmd=sys.argv[1]; pats=" + repr(DESTRUCTIVE_PATTERNS) + ";"
            " [print(f'\u26d4 GUARD: destructive command blocked: {p}') or sys.exit(1)"
            " for p in pats if re.search(p, cmd, re.I)]")

HOOKS = {
    "PreToolUse": [
        {
            "matcher": "Bash|PowerShell",
            # sys.executable, not bare `python` - Windows boxes often only have `py`
            "command": f'"{sys.executable}" -c "{GUARD_PY}" $TOOL_INPUT',
            "description": "Novium destructive-command guard",
        }
    ],
    "Stop": [
        {
            "matcher": "*",
            "command": "echo 'Novium skill contract: confirm required outputs before stopping.'",
            "description": "Novium skill contract reminder (fail-open, does not block)",
        },
        {
            "matcher": "*",
            "command": "echo 'Novium timeline cleanup (fail-open).'",
            "description": "Novium session timeline cleanup (fail-open)",
        },
    ],
}


def load_settings():
    if SETTINGS.exists():
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_settings(data):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(data, indent=2), encoding="utf-8")


def merge_hooks(settings, new_hooks):
    existing = settings.get("hooks", {})
    for event, hooks in new_hooks.items():
        cur = existing.get(event, [])
        # avoid duplicates by description
        descs = {h.get("description") for h in cur}
        for h in hooks:
            if h["description"] not in descs:
                cur.append(h)
        existing[event] = cur
    settings["hooks"] = existing
    return settings


def main():
    ap = argparse.ArgumentParser(description="Novium hooks installer")
    ap.add_argument("--dry-run", action="store_true", help="print what would be written; write nothing")
    args = ap.parse_args()

    settings = merge_hooks(load_settings(), HOOKS)
    if args.dry_run:
        print(f"# dry run - would write {SETTINGS}:")
        print(json.dumps(settings, indent=2))
        return
    save_settings(settings)
    print(f"\u2713 hooks installed in {SETTINGS}")
    for event, hooks in HOOKS.items():
        for h in hooks:
            print(f"  {event}: {h['description']}")


if __name__ == "__main__":
    main()