#!/usr/bin/env python3
"""
NOVIUM ROUTER CONFIDENCE SCORER
Scores a user request against each specialist skill description using keyword
overlap, returning (skill, confidence). Auto-route only when confidence >=
threshold (default 0.35, matches router.md); otherwise answer directly.

Usage:
  python .skill/bin/route-score.py "user request here"
  python .skill/bin/route-score.py --threshold 0.5 "user request"

Prints: SKILL<TAB>CONFIDENCE  e.g.  ceo-review	0.72
"""
import re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent

SPECIALISTS = {
    "ceo-review":   ["new idea", "worth building", "pitch", "strategy", "scope", "ambition", "think bigger", "product", "founder", "10-star", "build", "app", "should i build", "is this worth"],
    "eng-review":   ["architecture", "data flow", "edge cases", "design makes sense", "review architecture", "lock the plan", "diagram", "system", "buildable", "api", "endpoint", "architecture", "database", "schema"],
    "review":       ["review code", "diff", "blocking bugs", "pre-landing", "look at my changes", "bugs that pass CI", "production", "code review", "pull request", "diff"],
    "qa":           ["test site", "find bugs", "qa", "does this work", "reproduce", "regression", "api", "cli", "webhook", "test", "bug", "reproduce", "quality"],
    "ship":         ["ship", "push", "create pr", "land this", "send it", "tests", "pr", "release", "deploy", "publish", "merge"],
    "plan":         ["spec", "file an issue", "turn into a ticket", "vague intent", "executable spec", "ticket", "issue", "plan"],
    "guard":        ["destructive", "rm -rf", "drop table", "force-push", "safety scope", "careful", "guard", "delete", "drop"],
    "delegate":     ["sub-task", "sub-agent", "worktree", "multi-agent", "parallel", "delegate", "merge", "split", "parallelize"],
    "context-save": ["save progress", "checkpoint", "save my work", "context-save", "save state"],
    "context-restore": ["resume", "where was i", "restore", "context-restore", "where was i"],
    "recall": ["past decision", "what did we decide", "what did we learn", "how did we fix", "why did we choose", "recall", "remember", "last time", "memory", "previous session", "prior decision", "did we already"],
}

DEFAULT_THRESHOLD = 0.35


def parse_args(argv):
    """Return (threshold, request). Honors --threshold/-t (both forms)."""
    threshold = DEFAULT_THRESHOLD
    parts = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--threshold", "-t"):
            if i + 1 < len(argv):
                threshold = float(argv[i + 1])
                i += 1
        elif a.startswith("--threshold=") or a.startswith("-t="):
            threshold = float(a.split("=", 1)[1])
        else:
            parts.append(a)
        i += 1
    return threshold, " ".join(parts).strip()


def _kw_re(kw):
    """Word-boundary pattern; allows a trailing plural (sub-agent -> sub-agents).
    Fixes false positives like 'pr' matching inside 'progress'."""
    return re.compile(r"\b" + re.escape(kw) + r"s?(?!\w)")


def score(request, threshold=DEFAULT_THRESHOLD):
    """Return (skill, confidence). 'direct' when below threshold."""
    low = request.lower()
    results = []
    for skill, keywords in SPECIALISTS.items():
        matched = [kw for kw in keywords if _kw_re(kw).search(low)]
        if matched:
            # each matched keyword adds 0.4, capped at 1.0
            conf = min(1.0, len(matched) * 0.4)
            results.append((conf, skill, matched))
    results.sort(reverse=True)
    if results:
        best_conf, best_skill, _ = results[0]
        if best_conf >= threshold:
            return best_skill, best_conf
        return "direct", best_conf
    return "direct", 0.0


def main():
    threshold, request = parse_args(sys.argv[1:])
    if not request:
        request = sys.stdin.read().strip()
    if not request:
        print("direct\t0.00")
        return
    skill, conf = score(request, threshold)
    print(f"{skill}\t{conf:.2f}")


if __name__ == "__main__":
    main()