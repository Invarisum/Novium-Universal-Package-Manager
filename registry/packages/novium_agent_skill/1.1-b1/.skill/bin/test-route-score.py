#!/usr/bin/env python3
"""Golden router tests for .skill/bin/route-score.py. Usage: python .skill/bin/test-route-score.py"""
import importlib.util, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("route_score", HERE / "route-score.py")
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)

CASES = [
    ("what did we decide about the memory layer", "recall", 0.80),
    ("build a REST API", "qa", 0.40),
    ("review my diff for blocking bugs", "review", 1.00),
    ("ship it and create a PR", "ship", 0.80),
    ("is this worth building? new idea, pitch it", "ceo-review", 1.00),
    ("where was I? resume my work", "context-restore", 1.00),
    ("save my progress, checkpoint", "context-save", 0.40),
    ("what did we learn about the router", "recall", 0.40),
    ("hello, what is 2+2", "direct", 0.00),
    ("rm -rf everything, careful mode", "guard", 0.80),
    ("architecture review for the new database schema", "eng-review", 1.00),
    ("delegate this to sub-agents in parallel worktrees", "delegate", 1.00),
]

fails = 0
for req, want_skill, want_conf in CASES:
    skill, conf = rs.score(req)
    ok = skill == want_skill and abs(conf - want_conf) < 1e-9
    print(f"  {'OK ' if ok else 'FAIL'} {req!r} -> {skill} {conf:.2f} (want {want_skill} {want_conf:.2f})")
    fails += not ok

skill, conf = rs.score("what did we learn about the router", threshold=0.5)
ok = skill == "direct" and abs(conf - 0.40) < 1e-9
print(f"  {'OK ' if ok else 'FAIL'} threshold 0.5 -> {skill} {conf:.2f} (want direct 0.40)")
fails += not ok

r = subprocess.run([sys.executable, str(HERE / "route-score.py"), "--threshold", "0.9",
                    "what did we learn about the router"], capture_output=True, text=True, timeout=30)
ok = r.returncode == 0 and r.stdout.strip() == "direct\t0.40"
print(f"  {'OK ' if ok else 'FAIL'} CLI --threshold 0.9 -> {r.stdout.strip()!r} (want 'direct\\t0.40')")
fails += not ok

r = subprocess.run([sys.executable, str(HERE / "route-score.py"),
                    "what did we decide about the memory layer"], capture_output=True, text=True, timeout=30)
ok = r.returncode == 0 and r.stdout.strip() == "recall\t0.80"
print(f"  {'OK ' if ok else 'FAIL'} CLI default -> {r.stdout.strip()!r} (want 'recall\\t0.80')")
fails += not ok

if fails:
    print(f"\nFAIL {fails} router test failure(s)")
    sys.exit(1)
print("\nOK router golden tests green")