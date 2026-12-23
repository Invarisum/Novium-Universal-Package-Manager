#!/usr/bin/env python3
"""Repo integrity tests: Agent Skills spec conformance, secret scan, installer smoke.
Usage: python bin/test-repo.py   (exit 0 = all green)"""
import json, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILURES = []


def check(name, ok, detail=""):
    print(f"  {'OK ' if ok else 'FAIL'} {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def test_skills_spec():
    print("[skills: Agent Skills spec conformance]")
    skills_dir = ROOT / ".skill" / "skills"
    folders = sorted(p.name for p in skills_dir.iterdir() if p.is_dir())
    check("no legacy flat skills", not [p for p in skills_dir.iterdir() if p.suffix == ".md"])
    check("11 specialist folders", len(folders) == 11, f"{len(folders)}: {', '.join(folders)}")
    manifest = json.loads((ROOT / "novium.json").read_text(encoding="utf-8"))
    declared = set(manifest["ecosystem"]["skills"]["specialists"])
    check("novium.json specialists == folders", declared == set(folders),
          f"missing: {sorted(declared - set(folders))}, extra: {sorted(set(folders) - declared)}")
    for name in folders:
        p = skills_dir / name / "SKILL.md"
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        check(f"{name}: frontmatter present", bool(m))
        fm = {}
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    fm[k.strip()] = v.strip()
        check(f"{name}: name matches folder", fm.get("name") == name, fm.get("name", "<none>"))
        desc = fm.get("description", "")
        check(f"{name}: description 1-1024 chars", 0 < len(desc) <= 1024, f"{len(desc)} chars")


# Patterns are built by concatenation so this file never matches itself.
SECRET_PATTERNS = [
    ("openrouter key", r"sk" + r"-or-v1-[A-Za-z0-9]{20,}"),
    ("anthropic key", r"sk" + r"-ant-[A-Za-z0-9_-]{20,}"),
    ("github token", r"gh" + r"p_[A-Za-z0-9]{36}"),
    ("aws key", r"AKIA[0-9A-Z]{16}"),
    ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("slack token", r"xox" + r"[baprs]-[A-Za-z0-9-]{10,}"),
]


def test_secrets():
    print("[secrets: tracked-file scan]")
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                                 text=True, timeout=30).stdout.splitlines()
    except Exception:
        tracked = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
                   if p.is_file() and ".git" not in p.parts]
    skip_ext = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".gguf", ".ico"}
    hits = []
    for rel in tracked:
        p = ROOT / rel
        if p.suffix.lower() in skip_ext or not p.exists():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for label, pat in SECRET_PATTERNS:
            if re.search(pat, text):
                hits.append(f"{rel}: {label}")
    check("no secrets in tracked files", not hits, "; ".join(hits[:5]))


def test_installers():
    print("[installers: smoke]")
    try:
        r = subprocess.run(["node", "bin/install.mjs", "--help"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60)
        first = (r.stdout or r.stderr).strip().splitlines()
        check("install.mjs --help", r.returncode == 0 and "Usage" in (r.stdout or ""),
              first[0][:80] if first else "")
    except FileNotFoundError:
        print("  - node not available, skipped")
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ, HOME=td, USERPROFILE=td)
        r = subprocess.run([sys.executable, "bin/install-hooks.py"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60, env=env)
        settings = Path(td) / ".claude" / "settings.json"
        check("install-hooks writes settings", r.returncode == 0 and settings.exists(),
              r.stderr.strip()[:80] if r.returncode else "")
        if settings.exists():
            data = json.loads(settings.read_text(encoding="utf-8"))
            n1 = sum(len(v) for v in data.get("hooks", {}).values())
            check("3 hooks registered", n1 == 3, str(n1))
            subprocess.run([sys.executable, "bin/install-hooks.py"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60, env=env)
            data2 = json.loads(settings.read_text(encoding="utf-8"))
            n2 = sum(len(v) for v in data2.get("hooks", {}).values())
            check("idempotent re-run (no duplicates)", n2 == 3, str(n2))
            hook_cmd = data2["hooks"]["PreToolUse"][0]["command"]
            check("guard uses interpreter path (not bare python)",
                  hook_cmd.startswith('"') and " -c " in hook_cmd, hook_cmd[:60])
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ, HOME=td, USERPROFILE=td)
        subprocess.run([sys.executable, "bin/install-hooks.py", "--dry-run"], cwd=ROOT,
                       capture_output=True, text=True, timeout=60, env=env)
        check("--dry-run writes nothing", not (Path(td) / ".claude" / "settings.json").exists())


if __name__ == "__main__":
    test_skills_spec()
    test_secrets()
    test_installers()
    if FAILURES:
        print(f"\nFAIL {len(FAILURES)} failure(s): {FAILURES}")
        sys.exit(1)
    print("\nOK repo tests green")
    sys.exit(0)