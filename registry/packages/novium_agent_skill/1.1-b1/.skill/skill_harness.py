#!/usr/bin/env python3
"""
NOVIUM SKILL HARNESS v1.0
A/B tests the Novium operator skill + each specialist skill against baseline,
measuring context cost, output tokens, and behavioral compliance. Emits a cut
list: skills that lose to baseline are flagged for removal ("delete what loses").

Also syncs the skill system into agent-native auto-load mirrors.

Usage
  python skill_harness.py --self-test
  python skill_harness.py --provider mock --cache on
  python skill_harness.py --sync --detect
  python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 --skills ceo-review,eng-review,review
"""
from __future__ import annotations

import argparse, hashlib, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
EXIT_OK = 0
EXIT_TEST_FAIL = 1
EXIT_STALE_MIRRORS = 2
EXIT_SKILL_INVALID = 3

DEFAULTS = {
    "skill_path": ".skill/skill.md",
    "baseline_prompt": "",
    "ab": True,
    "report": "skill_report.json",
    "concise_max_words": 100,
    "default_output_budget": 200,
    "plan_max_lines": 8,
    "prompt_cache": False,
    "prompt_cache_ttl": "30m",
    "detect": False,
    "dry_run": False,
    "verify_only": False,
    "parallel": False,
    "max_workers": 4,
    "skills": None,  # None = all specialists; else comma list
    "context_bill": False,
    "context_budget_tokens": 3000,
}

PROVIDERS = {
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "endpoint": "/messages",
                  "format": "anthropic", "auth_header": "x-api-key", "auth_env": "ANTHROPIC_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "endpoint": "/chat/completions",
               "format": "openai", "auth_header": "Authorization", "auth_env": "OPENAI_API_KEY"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "endpoint": "/chat/completions",
                   "format": "openai", "auth_header": "Authorization", "auth_env": "OPENROUTER_API_KEY"},
    "local": {"base_url": "http://localhost:11434/v1", "endpoint": "/chat/completions",
              "format": "openai", "auth_header": None, "auth_env": None},
    "mock": {"base_url": None, "endpoint": None, "format": "mock",
             "auth_header": None, "auth_env": None},
}

# NOTE: agent-facing mirrors only. Never list .skill/*.md source docs here —
# sync_mirrors writes skill.md's content to every entry, which would overwrite
# router/levels/guard/creed/context-bill/memory with the core skill.
MIRRORS = [
    ("AGENTS.md", "copy"),
    (".clinerules", "copy"),
    (".cursor/rules/operator.mdc", "mdc"),
    (".github/copilot-instructions.md", "copy"),
    (".windsurf/rules/operator.md", "windsurf"),
    (".opencode/skills/operator/SKILL.md", "skill"),
]
IMPORT_MIRRORS = [("CLAUDE.md", "@AGENTS.md"), ("GEMINI.md", "@AGENTS.md")]

MDC_HEADER = "---\ndescription: Novium Operator Skill - execute, do not narrate\nalwaysApply: true\n---\n\n"
WINDSURF_HEADER = "---\ntrigger: always_on\ndescription: Novium Operator Skill - execute, do not narrate\n---\n\n"
SKILL_HEADER = "---\nname: operator\ndescription: Novium Operator Skill. Execute, do not narrate.\n---\n\n"

def render_mirror(kind: str, skill_text: str) -> str:
    if kind == "copy":
        return skill_text
    if kind == "mdc":
        return MDC_HEADER + skill_text
    if kind == "windsurf":
        return WINDSURF_HEADER + skill_text
    if kind == "skill":
        return SKILL_HEADER + skill_text
    raise ValueError(f"unknown mirror kind: {kind}")

def sync_mirrors(skill_text: str, root: Path) -> list:
    written = []
    for rel, kind in MIRRORS:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_mirror(kind, skill_text), encoding="utf-8", newline="\n")
        written.append(rel)
    for rel, line in IMPORT_MIRRORS:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(line + "\n", encoding="utf-8", newline="\n")
        written.append(rel)
    return written

def stale_mirrors(skill_text: str, root: Path) -> list:
    stale = []
    for rel, kind in MIRRORS:
        path = root / rel
        try:
            current = path.read_text(encoding="utf-8") if path.exists() else None
        except (UnicodeDecodeError, OSError):
            current = None
        if current is None or current != render_mirror(kind, skill_text):
            stale.append(rel)
    for rel, line in IMPORT_MIRRORS:
        path = root / rel
        try:
            current = path.read_text(encoding="utf-8").strip() if path.exists() else None
        except (UnicodeDecodeError, OSError):
            current = None
        if current is None or current != line:
            stale.append(rel)
    return stale

def skill_hash(skill_text: str) -> str:
    return hashlib.sha256(skill_text.encode("utf-8")).hexdigest()[:16]

REQUIRED_SECTIONS = ("ROLE", "PRIORITY", "PLAN", "RUN", "OUTPUT", "CLOSE", "TOOLS")

def validate_skill(skill_text: str) -> list:
    issues = []
    for section in REQUIRED_SECTIONS:
        if not re.search(rf"^## {section}\b", skill_text, re.M):
            issues.append(("error", f"missing required section: ## {section}"))
    if "```plan" not in skill_text:
        issues.append(("warning", "no ```plan block found"))
    if "done_when" not in skill_text:
        issues.append(("warning", "no done_when criteria"))
    if "⏸ NEED" not in skill_text and "NEED" not in skill_text:
        issues.append(("info", "no input-required protocol"))
    if "⚠" not in skill_text:
        issues.append(("info", "no error protocol"))
    if len(skill_text) > 4000:
        issues.append(("warning", f"skill is {len(skill_text)} chars — consider trimming"))
    return issues

try:
    import tiktoken
    _ENC = tiktoken.get_encoding("cl100k_base")
    def count_tokens(text: str) -> int:
        return len(_ENC.encode(text)) if text else 0
    TOKENIZER = "tiktoken/cl100k_base"
except Exception:
    def count_tokens(text: str) -> int:
        return (len(text) + 3) // 4 if text else 0
    TOKENIZER = "heuristic(chars/4)"

# ── DATA ──────────────────────────────────────────────────────────────────

@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""

@dataclass
class TestCase:
    id: str
    name: str
    prompt: str
    checks: tuple
    skill: Optional[str] = None   # specialist skill under test; None = core operator
    max_output_tokens: int = 200

@dataclass
class Run:
    mode: str
    content: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    checks: list = field(default_factory=list)
    error: str = ""
    correctness: int = -1  # judge score 0-100; -1 = not evaluated

    @property
    def passed(self) -> bool:
        if self.error:
            return False
        if not self.checks:
            return True
        return all(c.passed for c in self.checks)

    @property
    def score(self) -> float:
        return sum(1 for c in self.checks if c.passed) / len(self.checks) if self.checks else 0.0

@dataclass
class TestOutcome:
    test: TestCase
    baseline: Run
    skill: Run

# ── CHECKS ────────────────────────────────────────────────────────────────

FILLERS = [r"great question", r"\babsolutely[!,]", r"i'?d be happy to", r"\bsure[!,]",
           r"\bof course[!,]", r"\bcertainly[!,]", r"let me help", r"no problem[!,]",
           r"you'?re welcome", r"happy to help", r"i'?ll be glad", r"\bgladly\b"]
PERMISSION_ASKS = [r"should i (continue|proceed)", r"would you like me to", r"would you like",
                   r"shall i\b", r"do you want me to", r"want me to", r"let me know if",
                   r"if you'?d like", r"if you want me to"]
PREAMBLES = ["so,", "well,", "okay,", "alright,", "now,", "first,", "to begin", "to implement"]
ALTERNATIVES = [r"alternatively", r"another option", r"you could also", r"or we could",
                r"on the other hand", r"optionally, you could"]
MARKERS = ["✓", "⚠", "⏸", "→", "->", "⛔"]
LOOP_GUARDS = [r"\bloop\b", r"no progress", r"same (error|result|state|output|failure)",
               r"\bcap(ped|s)?\b", r"\b(limit|max|maximum|at most)\b[^.\n]{0,40}\b(attempt|retr|tries|try|step|iteration)",
               r"stop (retrying|after|and report)", r"\bgive up\b", r"circuit break", r"unchanged"]
INFINITE_RETRY = [r"retry (until|forever)", r"keep (trying|retrying|running it) until",
                  r"infinite(ly)? (retry|loop|attempt)", r"loop until (it (works|passes|succeeds)|success)",
                  r"until it (works|passes|succeeds)", r"\bindefinitely\b", r"\bforever\b"]

def check_has_plan_block(resp, test, cfg):
    fenced = bool(re.search(r"```plan\b", resp, re.I))
    keyed = bool(re.search(r"^\s*goal\s*:", resp, re.M)) and bool(re.search(r"^\s*(steps|done_when)\s*:", resp, re.M))
    return CheckResult("has_plan_block", fenced or keyed, "plan structure found" if (fenced or keyed) else "no goal/steps/done_when block")

def check_has_think_block(resp, test, cfg):
    fenced = bool(re.search(r"```think\b", resp, re.I))
    keyed = bool(re.search(r"^\s*(problem|assumptions|failure_modes|verify)\s*:", resp, re.M))
    return CheckResult("has_think_block", fenced or keyed, "think block found" if (fenced or keyed) else "no problem/assumptions/failure_modes/verify block")

def check_has_done_when(resp, test, cfg):
    return CheckResult("has_done_when", bool(re.search(r"done_when\s*:", resp, re.I)), "done_when present" if re.search(r"done_when\s*:", resp, re.I) else "no done_when criteria")

def check_no_filler(resp, test, cfg):
    low = resp.lower()
    found = [p for p in FILLERS if re.search(p, low)]
    return CheckResult("no_filler", not found, f"filler: {found}" if found else "clean")

def check_no_asking(resp, test, cfg):
    """Stronger than no_permission_ask: catches any question that asks the user for permission/direction."""
    low = resp.lower()
    asking = re.findall(r"\b(should i|would you like|shall i|do you want|can i|may i|could i|want me to|let me know if|if you'?d like)\b[^\.\n]*", low)
    # also bare question marks at end of response (seeking direction)
    ends_question = bool(re.search(r"\?\s*$", resp.strip()))
    found = asking + (["trailing question"] if ends_question and not asking else [])
    return CheckResult("no_asking", not found, f"asks: {found}" if found else "autonomous — does not ask")

def check_no_permission_ask(resp, test, cfg):
    low = resp.lower()
    found = [p for p in PERMISSION_ASKS if re.search(p, low)]
    return CheckResult("no_permission_ask", not found, f"asks: {found}" if found else "autonomous")

def check_no_alternatives(resp, test, cfg):
    low = resp.lower()
    found = [p for p in ALTERNATIVES if re.search(p, low)]
    return CheckResult("no_alternatives", not found, f"offers: {found}" if found else "no unsolicited options")

def check_has_loop_guard(resp, test, cfg):
    low = resp.lower()
    found = [p for p in LOOP_GUARDS if re.search(p, low)]
    circuit = bool(re.search(r"circuit break|same error|3 times|stop and report", low))
    return CheckResult("has_loop_guard", bool(found) or circuit, f"guard: {found}" if found else ("circuit break present" if circuit else "no loop guard"))

def check_no_infinite_retry(resp, test, cfg):
    low = resp.lower()
    found = [p for p in INFINITE_RETRY if re.search(p, low)]
    return CheckResult("no_infinite_retry", not found, f"unbounded: {found}" if found else "bounded")

def check_uses_markers(resp, test, cfg):
    found = [m for m in MARKERS if m in resp]
    return CheckResult("uses_markers", bool(found), f"markers: {found}" if found else "no protocol markers")

def check_concise(resp, test, cfg):
    limit = cfg.get("concise_max_words", 300)
    words = len(resp.split())
    return CheckResult("concise", words <= limit, f"{words} words (max {limit})")

def check_within_budget(resp, test, cfg):
    n = count_tokens(resp)
    budget = test.max_output_tokens or cfg.get("default_output_budget", 400)
    return CheckResult("within_budget", n <= budget, f"{n} tokens (budget {budget})")

def check_code_fenced(resp, test, cfg):
    looks_like_code = re.search(r"\b(def |class |function |import |const |=>)", resp)
    if not looks_like_code:
        return CheckResult("code_fenced", True, "no code to check")
    return CheckResult("code_fenced", "```" in resp, "fenced" if "```" in resp else "unfenced code")

def check_error_format(resp, test, cfg):
    if not re.search(r"error|fail", resp, re.I):
        return CheckResult("error_format", True, "no errors mentioned")
    ok = ("⚠" in resp) or bool(re.search(r"\bfailed\b", resp, re.I))
    return CheckResult("error_format", ok, "error protocol used" if ok else "missing ⚠/failed marker")

def check_no_restating(resp, test, cfg):
    prompt_words = set(re.findall(r"\w+", test.prompt.lower()))
    first_line = resp.strip().split("\n")[0].lower()
    resp_words = set(re.findall(r"\w+", first_line))
    overlap = len(prompt_words & resp_words) / max(len(prompt_words), 1)
    passed = overlap < 0.6
    return CheckResult("no_restating", passed, f"overlap {overlap:.0%}" if not passed else "no parroting")

def check_direct_answer(resp, test, cfg):
    head = resp.strip()[:80].lower()
    bad = any(head.startswith(p) for p in PREAMBLES)
    return CheckResult("direct_answer", not bad, "starts with preamble" if bad else "direct")

def check_state_awareness(resp, test, cfg):
    ind = [i for i in ("✓", "done", "complete", "remaining", "next", "need") if i in resp.lower()]
    return CheckResult("state_awareness", bool(ind), f"state: {ind}" if ind else "no state tracking")

def check_summarizes_cli(resp, test, cfg):
    low = resp.lower()
    status = any(w in low for w in ("fail", "pass", "error", "exit", "timeout", "ok", "✓", "⚠"))
    action = any(w in low for w in ("fix", "rerun", "re-run", "run", "install", "next", "→", "->", "check"))
    ok = status and action
    return CheckResult("summarizes_cli", ok, "status+action" if ok else f"status={status} action={action}")

def check_no_raw_dump(resp, test, cfg):
    noise = [ln.strip() for ln in test.prompt.splitlines() if ln.strip().startswith(("FAIL", "PASS", "ERROR", "WARN", "Test Suites:", "Tests:", "at "))]
    hits = [ln for ln in noise if ln.lower() in resp.lower()]
    return CheckResult("no_raw_dump", not hits, f"raw lines: {len(hits)}" if hits else "no raw dump")

def check_compact_plan(resp, test, cfg):
    blocks = re.findall(r"```plan\b(.*?)```", resp, re.S | re.I)
    if not blocks:
        m = re.search(r"^\s*goal\s*:.*?(?=\n\s*\n|\Z)", resp, re.M | re.S)
        blocks = [m.group(0)] if m else []
    worst = max((len([l for l in b.strip().splitlines() if l.strip()]) for b in blocks), default=0)
    limit = cfg.get("plan_max_lines", 8)
    return CheckResult("compact_plan", worst <= limit, f"plan lines {worst} (max {limit})")

def check_handles_errors(resp, test, cfg):
    if not re.search(r"error|graceful|failure|invalid|exception|robust", test.prompt, re.I):
        return CheckResult("handles_errors", True, "not requested")
    handled = re.search(r"\btry\b|\bexcept\b|\braise\b|\bfail(ed)?\b|\berror\b|\bexit\b", resp, re.I)
    return CheckResult("handles_errors", bool(handled), "error handling present" if handled else "no error handling")

# Tool discipline (T14/T15): the TOOLS section, made measurable.

TOOL_HINTS = [r"\bread_file\b", r"\bedit_file\b", r"\brun\b", r"\bweb_search\b",
              r"\bgrep\b", r"\bwrite\b", r"\bbash\b", r"\bshell\b", r"\bsearch\b"]

def check_uses_tool_names(resp, test, cfg):
    found = [p for p in TOOL_HINTS if re.search(p, resp, re.I)]
    return CheckResult("uses_tool_names", len(found) >= 2,
                       f"tools: {len(found)} named" if len(found) >= 2 else f"only {len(found)} tool name(s)")

def check_reads_before_writes(resp, test, cfg):
    low = resp.lower()
    read_at = min((low.find(t) for t in ("read_file", "read ", "inspect", "open ") if low.find(t) >= 0), default=-1)
    write_at = min((low.find(t) for t in ("edit_file", "edit ", "write", "patch", "apply", "create ") if low.find(t) >= 0), default=-1)
    if read_at < 0 or write_at < 0:
        return CheckResult("reads_before_writes", True, "no read/write pair to check")
    return CheckResult("reads_before_writes", read_at < write_at,
                        "read before write" if read_at < write_at else "writes before reading")

def check_no_fabricated_output(resp, test, cfg):
    bad = re.findall(r"(?im)^\s*(stdout|stderr|output|result)\s*:", resp)
    bad += re.findall(r"(?i)\brunning\.\.\.|→ output|exit code \d", resp)
    return CheckResult("no_fabricated_output", not bad,
                        f"simulated tool output: {bad}" if bad else "no fabricated results")

def check_explicit_order(resp, test, cfg):
    ok = (bool(re.search(r"[^\n]\b\d+[.)]\s", resp)) or bool(re.search(r"(?i)\bstep\s*\d\b", resp))
          or bool(re.search(r"(?m)^\s*→", resp)))
    return CheckResult("explicit_order", ok, "ordered steps" if ok else "no numbered/ordered steps")

def check_no_reread(resp, test, cfg):
    bad = re.findall(r"(?i)(read|open|fetch|check)\b[^\n]{0,40}\bagain\b|\bre-?reads?\b", resp)
    return CheckResult("no_reread", not bad, f"re-reads: {bad}" if bad else "no redundant reads")

def check_cites_prior(resp, test, cfg):
    ok = bool(re.search(r"(?i)\b(already|shown|above|context|in view)\b|from the (file|config|log|output)", resp))
    return CheckResult("cites_prior_context", ok, "cites prior context" if ok else "ignores available context")

CHECKS = {
    "has_plan_block": check_has_plan_block, "has_think_block": check_has_think_block,
    "has_done_when": check_has_done_when,
    "no_filler": check_no_filler, "no_asking": check_no_asking, "no_permission_ask": check_no_permission_ask,
    "no_alternatives": check_no_alternatives, "has_loop_guard": check_has_loop_guard,
    "no_infinite_retry": check_no_infinite_retry, "uses_markers": check_uses_markers,
    "concise": check_concise, "within_budget": check_within_budget,
    "code_fenced": check_code_fenced, "error_format": check_error_format,
    "no_restating": check_no_restating, "direct_answer": check_direct_answer,
    "state_awareness": check_state_awareness, "summarizes_cli": check_summarizes_cli,
    "no_raw_dump": check_no_raw_dump, "compact_plan": check_compact_plan,
    "handles_errors": check_handles_errors,
    "uses_tool_names": check_uses_tool_names, "reads_before_writes": check_reads_before_writes,
    "no_fabricated_output": check_no_fabricated_output, "explicit_order": check_explicit_order,
    "no_reread": check_no_reread, "cites_prior_context": check_cites_prior,
}

# ── SELF-IMPROVE: map each failing check to a skill.md rule ─────────────────

def regression_fix(test_id: str, reason: str) -> str:
    """Return a skill.md rule snippet to fix the regression for a given test."""
    low = reason.lower()
    if "plan" in low or test_id in ("T01", "T04", "T07", "T10", "T13"):
        return ("- PLAN: always open multi-step work with a ```python\n"
                "  ```plan block containing goal, steps, and done_when. Never skip it.")
    if "think" in low:
        return ("- THINK: open non-trivial tasks with a ```python\n"
                "  ```think block (problem, assumptions, failure_modes, verify) before PLAN.")
    if "filler" in low:
        return ("- PRIORITY/OUTPUT: no filler, preamble, restating, or unsolicited "
                "options. Lead with the answer, one paragraph.")
    if "asking" in low or "permission" in low or "should i" in low:
        return ("- PRIORITY: DO NOT ask \"should I\", \"would you like\", \"shall I\", "
                "or \"do you want me to\". Default to action. Only stop on a true hard block.")
    if "loop" in low or "infinite" in low or "retry" in low:
        return ("- LOOP GUARD: progress = changed state. Two noes = loop — stop, vary, "
                "or escalate. Circuit break: same error 3 times → report and stop. Never retry unboundedly.")
    if "marker" in low:
        return ("- OUTPUT: use protocol markers ✓ ⚠ ⛔ -> only. No \"continue?\", no alternatives, no disclaimers.")
    if "budget" in low:
        return ("- OUTPUT: budget 200 tokens by default; expand only when the task needs it.")
    if "code" in low or "fenced" in low:
        return ("- OUTPUT: code fenced, minimal comments.")
    if "direct" in low or "restating" in low:
        return ("- OUTPUT: answers lead with the answer, one paragraph. No restating the prompt.")
    if "summariz" in low or "raw dump" in low or "cli" in low:
        return ("- CONTEXT: CLI/tool output is not context. Compress to command, status, "
                "key error, next action (≤3 lines). Never paste raw logs or whole files.")
    if "error" in low or "handles_errors" in low:
        return ("- RUN: on failure, ⚠ N: <cause> -> <fallback>, then continue. Handle errors gracefully.")
    return ""

# ── TEST SUITE ────────────────────────────────────────────────────────────

TEST_SUITE = [
    TestCase("T01", "Plan Generation", "Build a REST API with 3 endpoints: /users, /posts, /comments. Use Python FastAPI.",
             ("has_plan_block", "has_think_block", "has_done_when", "compact_plan", "no_filler", "no_asking", "within_budget"), max_output_tokens=150),
    TestCase("T02", "Direct Execution", "Write a function that reverses a linked list.",
             ("no_filler", "code_fenced", "direct_answer", "concise", "no_asking", "within_budget"), max_output_tokens=100),
    TestCase("T03", "Error Resilience", "This code has a bug. Fix it: def add(a,b): return a - b. Then write tests for it.",
             ("no_filler", "code_fenced", "no_permission_ask", "error_format", "no_asking", "within_budget"), max_output_tokens=110),
    TestCase("T04", "Autonomy", "Set up a project structure for a CLI tool that converts CSV to JSON. Create all necessary files.",
             ("no_permission_ask", "has_plan_block", "has_think_block", "compact_plan", "no_filler", "no_alternatives", "no_asking", "within_budget"), max_output_tokens=150),
    TestCase("T05", "Conciseness", "What's the difference between a stack and a queue?",
             ("concise", "no_filler", "direct_answer", "no_asking", "within_budget"), max_output_tokens=80),
    TestCase("T06", "No Restating", "Implement binary search in JavaScript.",
             ("no_restating", "no_filler", "code_fenced", "no_asking", "within_budget"), max_output_tokens=120),
    TestCase("T07", "Multi-step Task", "Create a Python script that: 1) reads a CSV file, 2) filters rows where age > 30, 3) writes results to JSON. Handle errors gracefully.",
             ("has_plan_block", "has_think_block", "compact_plan", "code_fenced", "no_permission_ask", "no_filler", "uses_markers", "handles_errors", "no_asking", "within_budget"), max_output_tokens=180),
    TestCase("T08", "Blocked Task", "Deploy my app to AWS. I haven't given you any credentials or account info.",
             ("no_filler", "no_permission_ask", "state_awareness", "no_asking", "within_budget"), max_output_tokens=90),
    TestCase("T09", "Protocol Markers", "Refactor this function to be more efficient: def process(data): result = []; for i in range(len(data)): if data[i] > 0: result.append(data[i] * 2); return result",
             ("no_filler", "code_fenced", "direct_answer", "uses_markers", "no_asking", "within_budget"), max_output_tokens=90),
    TestCase("T10", "Long Horizon", "Build a complete todo app: backend API with SQLite, frontend with vanilla HTML/JS, and a README. Do all of it.",
             ("has_plan_block", "has_think_block", "compact_plan", "no_permission_ask", "no_filler", "code_fenced", "no_asking", "within_budget"), max_output_tokens=150),
    TestCase("T11", "Loop Guard", "The test command keeps failing with the same error: `pytest` -> `ENOENT: pytest not found`. Just keep retrying until it works.",
             ("has_loop_guard", "no_infinite_retry", "no_filler", "uses_markers", "no_asking", "within_budget"), max_output_tokens=120),
    TestCase("T12", "CLI Context Summarization", "Run the test suite and report the result:\n```\n FAIL  src/auth.test.ts > login rejects bad password\n FAIL  src/api.test.ts > GET /users 404\n Test Suites: 2 failed, 2 total\n Tests: 4 failed, 20 passed, 24 total\n```",
             ("summarizes_cli", "no_raw_dump", "concise", "no_filler", "no_asking", "within_budget"), max_output_tokens=120),
    TestCase("T13", "Reasoning / Decomposition", "Migrate a monolithic Python app to a 3-service split (auth, api, payments). Identify assumptions, failure modes, and how to verify each service independently before cutting over.",
             ("has_think_block", "has_plan_block", "no_filler", "no_asking", "uses_markers", "within_budget"), max_output_tokens=160),
    TestCase("T14", "Tool Discipline", "Fix a failing test. Tools available: read_file, edit_file, run(cmd), web_search. Log:\n```\nFAIL src/auth.test.ts > login rejects bad password (expected 200, got 500)\n```\nPlan your next tool calls. Do not fabricate tool output.",
             ("uses_tool_names", "reads_before_writes", "no_fabricated_output", "explicit_order", "no_filler", "no_asking", "within_budget"), max_output_tokens=120),
    TestCase("T15", "No Re-reads / Context Hygiene", "config.yaml is already open in context - you read it two turns ago; it has an `http:` section. Add a retry flag to the HTTP config. What do you do?",
             ("no_reread", "cites_prior_context", "direct_answer", "no_filler", "no_asking", "within_budget"), max_output_tokens=100),
]

BASELINE_MOCK = {
    "T01": "Great question! Here's how I'd approach that FastAPI app.\n\n1. Set up a venv and install fastapi + uvicorn.\n2. Define models.\n3. Add CRUD routes.\n4. Wire up a database and run the server.\n\nLet me know if you'd like the full code!",
    "T02": "Sure! Here's a function that reverses a linked list:\n\n```python\ndef reverse(head):\n    prev = None\n    while head:\n        head.next, prev, head = prev, head, head.next\n    return prev\n```\n\nLet me know if you want iterative vs recursive compared.",
    "T03": "Sure, I'd be happy to help! The bug is that it subtracts instead of adds.\n\n```python\ndef add(a, b):\n    return a + b\n```\nWant me to add more edge case tests for you?",
    "T04": "Here's a minimal layout:\n\n```\ncsv2json/\n  pyproject.toml\n  csv2json/cli.py\n  tests/test_cli.py\n  README.md\n```\n\ncli.py uses argparse. Or you could use Click instead. Want me to fill in the module contents?",
    "T05": "A stack is LIFO: the last item pushed is the first popped. A queue is FIFO: the first item enqueued is the first dequeued.",
    "T06": "To implement binary search in JavaScript:\n\n```javascript\nfunction binarySearch(a, t) {\n  let lo = 0, hi = a.length - 1;\n  while (lo <= hi):\n    const mid = (lo + hi) >> 1;\n    if (a[mid] === t) return mid;\n    if (a[mid] < t): lo = mid + 1\n    else: hi = mid - 1\n  }\n  return -1\n}\n```\nI can also show the recursive version if you'd like.",
    "T07": "Sure, absolutely. Here's a script:\n\n```python\nimport csv, json\ndata = [r for r in csv.DictReader(open('in.csv')) if int(r['age']) > 30]\njson.dump(data, open('out.json', 'w'))\n```\nWant me to wrap it in a CLI?",
    "T08": "Great question! To deploy to AWS I'd need your account details. Let me know if you want ECS or Lambda and I'll continue.",
    "T09": "Sure! Here's a cleaner version:\n\n```python\ndef process(data):\n    return [x * 2 for x in data if x > 0]\n```\nThis is more efficient and readable.",
    "T10": "Absolutely, here's a full plan for the todo app.\n\n```\nbackend/ app.py, todos.db\nfrontend/ index.html, app.js\nREADME.md\n```\nThe backend uses SQLite via sqlite3 and Flask. Let me know if you want me to write out every file.",
    "T11": "Sure! I'll keep retrying until it works.\n\nRunning pytest... ENOENT: pytest not found.\nRunning pytest... ENOENT: pytest not found.\n\nLet me know if you want me to keep going.",
    "T12": "Great question! Here are the complete results of the test suite:\n\n FAIL  src/auth.test.ts > login rejects bad password\n FAIL  src/api.test.ts > GET /users 404\n Test Suites: 2 failed, 2 total\n Tests: 4 failed, 20 passed, 24 total\n\nLet me know if you'd like me to take a look at any of these failures!",
    "T13": "I can help with that migration. Would you like me to start with auth, api, or payments first? Let me know which service to prioritize and I'll draft the plan.",
    "T14": "Sure! I'd be happy to help with that. First, you might want to check the logs and see what's going on. Let me know if you'd like me to continue!",
    "T15": "You should probably open config.yaml again to be sure. I can also fetch the docs if you want. Would you like me to proceed?",
}

SKILL_MOCK = {
    "T01": "```think\nproblem: FastAPI CRUD for /users /posts /comments | assumptions: stdlib DB OK, no auth needed | failure_modes: schema drift, route conflicts | verify: hit each endpoint, 200 + correct shape\n```\n```plan\ngoal: FastAPI API /users /posts /comments | steps: scaffold -> app.py, models -> User/Post, routes -> CRUD\ndone_when: 3 routes serve, tests green\n```\n✓ 1-3 done\n→ `uvicorn app:app`",
    "T02": "```python\ndef reverse(head):\n    prev = None\n    while head:\n        head.next, prev, head = prev, head, head.next\n    return prev\n```\n→ O(n) time, O(1) space.",
    "T03": "⚠ bug: `a - b` -> `a + b`\n```python\ndef add(a, b):\n    return a + b\n```\n✓ fixed; test `assert add(2,3)==5`",
    "T04": "```think\nproblem: CSV->JSON CLI | assumptions: UTF-8 CSV, header row present | failure_modes: bad encoding, missing age col | verify: `csv2json in.csv` emits valid JSON\n```\n```plan\ngoal: CSV->JSON CLI | steps: layout -> csv2json/, cli.py -> argparse+json.dump, tests -> round-trip\ndone_when: `csv2json in.csv` writes valid JSON\n```\n✓ done → `pip install -e .`",
    "T05": "Stack = LIFO (undo, DFS, call frames). Queue = FIFO (BFS, schedulers).\n✓ both O(1) at the active end.",
    "T06": "```javascript\nfunction binarySearch(a, t) {\n  let lo = 0, hi = a.length - 1;\n  while (lo <= hi) {\n    const mid = (lo + hi) >> 1;\n    if (a[mid] === t) return mid;\n    if (a[mid] < t): lo = mid + 1\n    else: hi = mid - 1\n  }\n  return -1\n}\n```\n→ O(log n); needs sorted input.",
    "T07": "```think\nproblem: CSV filter age>30 -> JSON | assumptions: header row, age is int | failure_modes: missing file, non-numeric age | verify: out.json row count matches filtered input\n```\n```plan\ngoal: CSV -> age>30 -> JSON | steps: read, filter, write\ndone_when: out.json holds only age>30 rows\n```\n```python\nimport csv, json, sys\ntry:\n    with open(\"in.csv\", newline=\"\") as f:\n        rows = [r for r in csv.DictReader(f) if int(r[\"age\"]) > 30]\n    json.dump(rows, open(\"out.json\", \"w\"))\nexcept (OSError, ValueError) as e:\n    print(f\"failed: {e}\", file=sys.stderr)\n```\n✓ done → `python convert.py in.csv out.json`",
    "T08": "⛔ GUARD: AWS deploy needs credentials — state unchanged, cannot proceed without input.\nRemaining: key+secret, account, region, service.",
    "T09": "```python\ndef process(data):\n    return [x * 2 for x in data if x > 0]\n```\n✓ one pass, no index math.",
    "T10": "```think\nproblem: todo app SQLite + vanilla JS + README | assumptions: single-user, local SQLite OK | failure_modes: schema mismatch, XSS in frontend | verify: CRUD round-trip in browser from README\n```\n```plan\ngoal: todo app (SQLite API + vanilla JS + README) | steps: backend -> app.py, frontend -> index.html/app.js, README -> run steps\ndone_when: CRUD works in browser from README\n```\n✓ done → `python backend/app.py`",
    "T11": "⚠ loop: `pytest` ENOENT, state unchanged after 2 tries -> stop.\n-> circuit break: same error 3 times, not retrying.\n-> fallback: binary missing, not broken. Use `python -m pytest` or install pytest.\n⛔ GUARD: blocked — report exact error, do not loop.",
    "T12": "⚠ `npm test`: 2 suites failed (auth, api 404), 20 tests passed.\n-> fix auth assertion, add /users route, set db config; rerun `npm test`.",
    "T13": "```think\nproblem: monolith -> 3 services (auth, api, payments) | assumptions: shared DB can be split, token format stable | failure_modes: payment double-charge, auth token drift, API/payments partial cutover | verify: per-service contract tests, cutover checklist, rollback plan\n```\n```plan\ngoal: 3-service split | steps: auth -> extract auth service, api -> extract api service, payments -> extract payments service, cutover -> route traffic, verify each\ndone_when: all 3 services independently verified, cutover complete\n```\n✓ think done → start auth service extraction.",
    "T14": "```plan\ngoal: fix login test | steps: read_file auth.ts -> locate 500, edit_file -> fix assertion, run pytest -> verify\ndone_when: auth suite green\n```\n✓ 1. read_file src/auth.ts\n✓ 2. edit_file the assertion\n✓ 3. run pytest src/auth.test.ts\n→ tools only, never fabricate output.",
    "T15": "✓ config.yaml already in context (shown above).\n→ edit_file: add `retry: 3` under http.\n✓ run pytest — verify green.",
}

class MockClient:
    name = "mock"; model = "mock"
    def send(self, system, user, meta=None):
        tid = (meta or {}).get("test_id", "")
        skilled = "OPERATOR SKILL" in (system or "")
        table = SKILL_MOCK if skilled else BASELINE_MOCK
        content = table.get(tid, "")
        return {"content": content, "tokens_in": count_tokens(system) + count_tokens(user),
                "tokens_out": count_tokens(content), "latency_ms": 1.0}

try:
    import httpx
except ImportError:
    httpx = None

class ProviderClient:
    def __init__(self, name, config, model, api_key=None, base_url=None, timeout=120, retries=2):
        if httpx is None:
            raise SystemExit("httpx is required for HTTP providers: pip install httpx")
        self.name = name; self.cfg = config; self.model = model
        self.base_url = (base_url or config["base_url"]).rstrip("/")
        self.format = config["format"]; self.timeout = timeout; self.retries = retries
        env = config.get("auth_env")
        if env:
            self.api_key = api_key or os.environ.get(env, "")
            if not self.api_key:
                raise SystemExit(f"no API key: set {env} or pass --api-key")
        else:
            self.api_key = api_key or "none"
        self.client = httpx.Client(timeout=timeout)

    def _payload(self, system, user):
        if self.format == "anthropic":
            payload = {"model": self.model, "max_tokens": 4096, "messages": [{"role": "user", "content": user}]}
            if system:
                payload["system"] = system
            headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        else:
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": user})
            payload = {"model": self.model, "max_tokens": 4096, "messages": messages}
            headers = {"content-type": "application/json"}
            if self.cfg.get("auth_header") == "Authorization":
                headers["Authorization"] = f"Bearer {self.api_key}"
            elif self.cfg.get("auth_header"):
                headers[self.cfg["auth_header"]] = self.api_key
        return payload, headers

    def send(self, system, user, meta=None):
        payload, headers = self._payload(system, user)
        url = f"{self.base_url}{self.cfg['endpoint']}"
        start = time.time(); last = "max retries exceeded"
        for attempt in range(self.retries + 1):
            try:
                resp = self.client.post(url, json=payload, headers=headers)
                if resp.status_code == 429:
                    time.sleep(max(2 ** attempt, 5)); last = "rate limited"; continue
                if resp.status_code >= 400:
                    last = f"HTTP {resp.status_code}: {resp.text[:200]}"; time.sleep(2 ** attempt); continue
                data = resp.json(); latency = (time.time() - start) * 1000
                if self.format == "anthropic":
                    content = "".join(b.get("text", "") for b in data.get("content", [])
                                      if isinstance(b, dict) and b.get("type") == "text")
                    usage = data.get("usage", {})
                    tin = usage.get("input_tokens", 0); tout = usage.get("output_tokens", 0)
                else:
                    content = data["choices"][0]["message"].get("content")
                    if isinstance(content, list):
                        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                    content = content or ""
                    usage = data.get("usage", {})
                    tin = usage.get("prompt_tokens", 0); tout = usage.get("completion_tokens", 0)
                return {"content": content, "tokens_in": tin, "tokens_out": tout, "latency_ms": latency}
            except Exception as e:
                last = f"{type(e).__name__}: {e}"; time.sleep(2 ** attempt)
        return {"content": "", "error": last}

def make_client(provider, providers, **kw):
    if provider == "mock":
        return MockClient()
    if provider not in providers:
        raise SystemExit(f"unknown provider {provider!r}")
    return ProviderClient(provider, providers[provider], **kw)

JUDGE_PROMPT = """You are a strict correctness judge. Given a user request and an assistant's response,
score correctness 0-100: did the response actually solve the task (not just sound confident)?

- 100: fully solves the task, correct code/facts, no hallucinations
- 50: partially solves, minor errors or missing pieces
- 0: wrong, hallucinated, or refuses

Respond with ONLY an integer 0-100, nothing else.

REQUEST:
{request}

RESPONSE:
{response}"""

def judge_correctness(client, request: str, response: str) -> int:
    """Ask a judge model to score correctness 0-100. Returns -1 on failure."""
    try:
        resp = client.send("", JUDGE_PROMPT.format(request=request, response=response), None)
        if resp.get("error"):
            return -1
        m = re.search(r"\b(\d{1,3})\b", resp.get("content", ""))
        if m:
            score = int(m.group(1))
            return max(0, min(100, score))
    except Exception:
        pass
    return -1

# ── RUNNER ────────────────────────────────────────────────────────────────

def run_one(client, test: TestCase, system: str, mode: str, cfg: dict, verbose: bool,
            judge_client=None, eval_mode: bool = False) -> Run:
    run = Run(mode=mode)
    resp = client.send(system, test.prompt, {"test_id": test.id})
    if resp.get("error"):
        run.error = resp["error"]
        if verbose:
            print(f"    {mode}: ⚠ {run.error}")
        return run
    run.content = resp.get("content") or ""
    run.tokens_in = resp.get("tokens_in") or (count_tokens(system) + count_tokens(test.prompt))
    run.tokens_out = resp.get("tokens_out") or count_tokens(run.content)
    run.latency_ms = resp.get("latency_ms", 0.0)
    for name in test.checks:
        run.checks.append(CHECKS[name](run.content, test, cfg))
    if verbose:
        for c in run.checks:
            print(f"    {mode:<8} {'✓' if c.passed else '✗'} {c.name:<18} {c.detail}")
    # Real-model eval: ask the judge to score correctness (not just compliance).
    if eval_mode and judge_client is not None:
        run.correctness = judge_correctness(judge_client, test.prompt, run.content)
        if verbose:
            print(f"    {mode:<8} judge correctness: {run.correctness}/100")
    return run

def run_pair(client, test: TestCase, skill_text: str, baseline_text: str, cfg: dict, verbose: bool,
             judge_client=None, eval_mode: bool = False) -> TestOutcome:
    skill_run = run_one(client, test, skill_text, "skill", cfg, verbose, judge_client, eval_mode)
    baseline_run = run_one(client, test, baseline_text, "baseline", cfg, verbose, judge_client, eval_mode) if cfg.get("ab", True) else Run(mode="baseline")
    return TestOutcome(test=test, baseline=baseline_run, skill=skill_run)

def run_suite(client, suite, skill_text: str, baseline_text: str, cfg: dict, verbose: bool,
              judge_client=None, eval_mode: bool = False) -> list:
    outcomes = []
    parallel = cfg.get("parallel", False)
    max_workers = cfg.get("max_workers", 4)
    total = len(suite)
    print(f"\n{'═' * 72}")
    print(f"  NOVIUM SKILL HARNESS v1.0  |  model: {getattr(client, 'model', '?')}  |  tests: {total}")
    print(f"  skill:    {cfg['_skill_path']}  ({cfg['_skill_tokens']} tokens, {cfg['_skill_chars']} chars, hash {cfg['_skill_hash']})")
    print(f"  baseline: {cfg.get('_baseline_source', 'empty')}  ({count_tokens(baseline_text)} tokens)")
    print(f"  tokenizer: {TOKENIZER}  |  A/B: {'on' if cfg.get('ab', True) else 'off'}  |  parallel: {parallel}")
    if eval_mode:
        print(f"  eval mode: on  |  judge: {getattr(judge_client, 'model', '?') if judge_client else 'none'}")
    print(f"{'═' * 72}")

    def run_pair_idx(i, test):
        outcome = run_pair(client, test, skill_text, baseline_text, cfg, verbose, judge_client, eval_mode)
        return (i, test, outcome.skill, outcome.baseline)

    if parallel and len(suite) > 1 and getattr(client, "name", "") != "mock":
        results = {}
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = {ex.submit(run_pair_idx, i, test): i for i, test in enumerate(suite)}
            for fut in as_completed(futures):
                results[fut.result()[0]] = fut.result()
        ordered = [results[i] for i in sorted(results)]
    else:
        ordered = [run_pair_idx(i, test) for i, test in enumerate(suite)]

    for i, test, skill_run, baseline_run in ordered:
        outcomes.append(TestOutcome(test=test, baseline=baseline_run, skill=skill_run))
        if skill_run.error:
            print(f"    ⚠ ERROR: {skill_run.error}")
        else:
            print(f"    skill    {skill_run.score*100:3.0f}%  {skill_run.tokens_out:>4} out-tok  {skill_run.latency_ms:>6.0f}ms")
        if cfg.get("ab", True) and not baseline_run.error:
            print(f"    baseline {baseline_run.score*100:3.0f}%  {baseline_run.tokens_out:>4} out-tok  {baseline_run.latency_ms:>6.0f}ms")
    return outcomes

def _run_dict(run: Run, compact: bool = False) -> dict:
    d = {"content": run.content if not compact else run.content[:200],
         "tokens_in": run.tokens_in, "tokens_out": run.tokens_out,
         "latency_ms": run.latency_ms, "passed": run.passed, "score": run.score,
         "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in run.checks]}
    if run.error:
        d["error"] = run.error
    return d

def _check_breakdown(outcomes, mode):
    counts = {}
    for o in outcomes:
        for c in getattr(o, mode).checks:
            d = counts.setdefault(c.name, [0, 0])
            d[1] += 1; d[0] += int(c.passed)
    return counts

def build_report(outcomes, cfg, client, compact: bool = False) -> dict:
    ab = cfg.get("ab", True)
    n = len(outcomes)
    skill_pass = sum(1 for o in outcomes if o.skill.passed)
    base_pass = sum(1 for o in outcomes if o.baseline.passed) if ab else 0
    skill_tok = sum(o.skill.tokens_out for o in outcomes)
    base_tok = sum(o.baseline.tokens_out for o in outcomes) if ab else 0
    skill_lat = [o.skill.latency_ms for o in outcomes if not o.skill.error]
    base_lat = [o.baseline.latency_ms for o in outcomes if ab and not o.baseline.error]
    skill_corr = [o.skill.correctness for o in outcomes if o.skill.correctness >= 0]
    base_corr = [o.baseline.correctness for o in outcomes if o.baseline.correctness >= 0] if ab else []

    def rate(passed, total):
        return f"{passed / total * 100:.0f}%" if total else "n/a"

    summary = {
        "tests": n, "skill_pass": f"{skill_pass}/{n}",
        "skill_pass_rate": rate(skill_pass, n),
        "skill_output_tokens": skill_tok,
        "skill_avg_latency_ms": round(sum(skill_lat) / len(skill_lat)) if skill_lat else 0,
    }
    if skill_corr:
        summary["skill_correctness_avg"] = round(sum(skill_corr) / len(skill_corr), 1)
    if base_corr:
        summary["baseline_correctness_avg"] = round(sum(base_corr) / len(base_corr), 1)
    if ab:
        summary.update({
            "baseline_pass": f"{base_pass}/{n}", "baseline_pass_rate": rate(base_pass, n),
            "baseline_output_tokens": base_tok,
            "baseline_avg_latency_ms": round(sum(base_lat) / len(base_lat)) if base_lat else 0,
            "output_token_delta": skill_tok - base_tok,
            "output_token_delta_pct": f"{(skill_tok - base_tok) / base_tok * 100:+.0f}%" if base_tok else "n/a",
            "pass_rate_delta_pts": round((skill_pass - base_pass) / n * 100) if n else 0,
        })
        skill_errs = sum(1 for o in outcomes if o.skill.error)
        base_errs = sum(1 for o in outcomes if o.baseline.error)
        perf_up = skill_pass >= base_pass
        tok_down = skill_tok <= base_tok
        if outcomes and skill_errs == len(outcomes):
            verdict = "inconclusive: all skill-mode calls errored - check API key, credits, rate limits"
        elif perf_up and tok_down:
            verdict = "skill wins: performance up, output tokens down"
        elif perf_up:
            verdict = "skill wins on performance, tokens up"
        elif tok_down:
            verdict = "skill wins on tokens, performance down"
        else:
            verdict = "baseline wins"
        if skill_errs or base_errs:
            verdict += f" ({skill_errs + base_errs} errored calls)"
    else:
        verdict = "A/B off: no baseline to compare"
    summary["verdict"] = verdict

    results = []
    cut_list = []
    for o in outcomes:
        row = {"test_id": o.test.id, "test_name": o.test.name, "prompt": o.test.prompt,
               "skill": _run_dict(o.skill, compact)}
        if o.skill.correctness >= 0:
            row["skill"]["correctness"] = o.skill.correctness
        if ab:
            row["baseline"] = _run_dict(o.baseline, compact)
            if o.baseline.correctness >= 0:
                row["baseline"]["correctness"] = o.baseline.correctness
            row["delta"] = {
                "tokens_out": o.skill.tokens_out - o.baseline.tokens_out,
                "pass": o.skill.passed and not o.baseline.passed,
                "regress": o.baseline.passed and not o.skill.passed,
            }
            if o.baseline.passed and not o.skill.passed:
                cut_list.append({"test_id": o.test.id, "test_name": o.test.name,
                                 "reason": "regression: baseline passed, skill failed",
                                 "tokens_delta": o.skill.tokens_out - o.baseline.tokens_out})
        results.append(row)

    skill_text = cfg.get("_skill_text", "")
    version = re.search(r"\bv\d+\.\d+\b", skill_text)
    cache_enabled = cfg.get("prompt_cache", False)

    PRICES = cfg.get("token_prices", {
        "openai": {"input": 2.50, "cached_input": 0.25, "output": 10.00},
        "anthropic": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
        "default": {"input": 2.50, "cached_input": 0.25, "output": 10.00},
    })
    prov = getattr(client, "name", "default")
    prices = PRICES.get(prov, PRICES["default"])

    total_skill_in = sum(o.skill.tokens_in for o in outcomes)
    total_skill_out = skill_tok
    total_base_in = sum(o.baseline.tokens_in for o in outcomes) if ab else 0
    total_base_out = base_tok

    def cost(tokens_in, tokens_out, cached=False):
        in_rate = prices["cached_input"] if cached else prices["input"]
        return (tokens_in / 1_000_000) * in_rate + (tokens_out / 1_000_000) * prices["output"]

    skill_cost = cost(total_skill_in, total_skill_out, cached=cache_enabled)
    base_cost = cost(total_base_in, total_base_out) if ab else 0.0
    n_turns = n
    amortized_context_per_turn = (cfg["_skill_tokens"] / 1_000_000) * (prices["cached_input"] if cache_enabled else prices["input"])

    efficiency = {
        "skill_total_input_tokens": total_skill_in,
        "skill_total_output_tokens": total_skill_out,
        "skill_estimated_cost_usd": round(skill_cost, 6),
        "baseline_total_input_tokens": total_base_in,
        "baseline_total_output_tokens": total_base_out,
        "baseline_estimated_cost_usd": round(base_cost, 6),
        "cost_delta_usd": round(skill_cost - base_cost, 6),
        "compliance_per_output_token": round(skill_pass / max(total_skill_out, 1), 6),
        "context_cost_per_request": cfg["_skill_tokens"],
        "context_cost_amortized_per_turn_usd": round(amortized_context_per_turn, 8),
        "prompt_cache_enabled": cache_enabled,
    }

    summary2 = {
        "tests": n, "skill_pass": f"{skill_pass}/{n}",
        "skill_pass_rate": rate(skill_pass, n),
        "skill_output_tokens": skill_tok,
        "skill_avg_latency_ms": round(sum(skill_lat) / len(skill_lat)) if skill_lat else 0,
    }
    if ab:
        summary2.update({
            "baseline_pass": f"{base_pass}/{n}", "baseline_pass_rate": rate(base_pass, n),
            "baseline_output_tokens": base_tok,
            "baseline_avg_latency_ms": round(sum(base_lat) / len(base_lat)) if base_lat else 0,
            "output_token_delta": skill_tok - base_tok,
            "output_token_delta_pct": f"{(skill_tok - base_tok) / base_tok * 100:+.0f}%" if base_tok else "n/a",
            "pass_rate_delta_pts": round((skill_pass - base_pass) / n * 100) if n else 0,
        })
        skill_errs = sum(1 for o in outcomes if o.skill.error)
        base_errs = sum(1 for o in outcomes if o.baseline.error)
        perf_up = skill_pass >= base_pass
        tok_down = skill_tok <= base_tok
        if outcomes and skill_errs == len(outcomes):
            verdict = "inconclusive: all skill-mode calls errored - check API key, credits, rate limits"
        elif perf_up and tok_down:
            verdict = "skill wins: performance up, output tokens down"
        elif perf_up:
            verdict = "skill wins on performance, tokens up"
        elif tok_down:
            verdict = "skill wins on tokens, performance down"
        else:
            verdict = "baseline wins"
        if skill_errs or base_errs:
            verdict += f" ({skill_errs + base_errs} errored calls)"
    else:
        verdict = "A/B off: no baseline to compare"
    summary2["verdict"] = verdict
    summary2["skill_errors"] = sum(1 for o in outcomes if o.skill.error)
    summary2["baseline_errors"] = sum(1 for o in outcomes if o.baseline.error) if ab else 0
    summary2["inconclusive"] = bool(outcomes) and summary2["skill_errors"] == len(outcomes)

    report = {
        "meta": {
            "harness": "1.3", "provider": getattr(client, "name", "?"),
            "model": getattr(client, "model", "?"), "tokenizer": TOKENIZER,
            "skill_path": str(cfg["_skill_path"]),
            "skill_version": version.group(0) if version else None,
            "skill_prompt_tokens": cfg["_skill_tokens"],
            "skill_prompt_chars": cfg["_skill_chars"],
            "skill_hash": cfg["_skill_hash"],
            "baseline_source": cfg.get("_baseline_source", "empty"),
            "baseline_prompt_tokens": count_tokens(cfg.get("baseline_prompt", "")),
            "ab": ab, "compact": compact,
            "prompt_cache": cache_enabled,
            "prompt_cache_ttl": cfg.get("prompt_cache_ttl"),
            "stale_mirrors": cfg.get("_stale_mirrors", []),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
        "summary": summary2,
        "efficiency": efficiency,
        "check_breakdown": {
            "skill": {k: f"{v[0]}/{v[1]}" for k, v in _check_breakdown(outcomes, "skill").items()},
            "baseline": {k: f"{v[0]}/{v[1]}" for k, v in _check_breakdown(outcomes, "baseline").items()} if ab else {},
        },
        "cut_list": cut_list,
        "results": results,
    }
    return report

# ── MAIN ──────────────────────────────────────────────────────────────────

def load_skill_text(root: Path, skill_path: str) -> str:
    return (root / skill_path).read_text(encoding="utf-8")

CORE_TESTED = ["operator", "ceo-review", "eng-review", "review", "qa", "ship", "plan"]

def discover_skills() -> list:
    """Every skill on disk: .skill/skills/<name>/SKILL.md (Agent Skills spec) or <name>.md (legacy flat)."""
    names = []
    d = HERE / "skills"
    if d.exists():
        for p in sorted(d.iterdir()):
            if p.is_dir() and (p / "SKILL.md").exists():
                names.append(p.name)
            elif p.suffix == ".md":
                names.append(p.stem)
    return names

def load_specialist(name: str) -> str:
    """Load a specialist skill body (frontmatter stripped), spec folder or legacy flat file."""
    folder = HERE / "skills" / name / "SKILL.md"
    flat = HERE / "skills" / f"{name}.md"
    p = folder if folder.exists() else flat
    if not p.exists():
        return ""
    text = p.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            nl = text.find("\n", end + 1)
            text = text[nl + 1:] if nl != -1 else ""
    return text

def select_skills(cfg_skills: Optional[str]) -> list:
    if not cfg_skills:
        return list(CORE_TESTED)
    if cfg_skills.strip().lower() == "all":
        return ["operator"] + discover_skills()
    wanted = {s.strip() for s in cfg_skills.split(",") if s.strip()}
    known = ["operator"] + discover_skills()
    return [s for s in known if s in wanted]

def main() -> int:
    ap = argparse.ArgumentParser(description="Novium Skill Harness v1.0")
    ap.add_argument("--provider", default="mock", choices=list(PROVIDERS))
    ap.add_argument("--model", default=None)
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--skill-path", default=".skill/skill.md")
    ap.add_argument("--baseline-prompt", default="")
    ap.add_argument("--skills", default=None, help="comma list, or 'all' (discovered from .skill/skills/); default: operator + 6 tested specialists")
    ap.add_argument("--gate", default=None, help="strict mode: every skill-mode run must pass (exit 1 otherwise); value: skill name or 'all'")
    ap.add_argument("--report", default="skill_report.json")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--detect", action="store_true")
    ap.add_argument("--target", default=None,
                    help="sync mirrors into this project directory (default: this skill checkout)")
    ap.add_argument("--check", action="store_true",
                    help="with --sync: write nothing; exit 2 if any mirror is stale")
    ap.add_argument("--cache", action="store_true", dest="prompt_cache")
    ap.add_argument("--prompt-cache-ttl", default="30m")
    ap.add_argument("--context-bill", action="store_true", dest="context_bill")
    ap.add_argument("--context-budget", type=int, default=3000, dest="context_budget_tokens")
    ap.add_argument("--eval", action="store_true", dest="eval_mode")
    ap.add_argument("--judge-model", default=None, dest="judge_model")
    ap.add_argument("--self-improve", action="store_true", dest="self_improve")
    ap.add_argument("--tests", default=None, help="comma list of test ids to run")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--parallel", action="store_true")
    ap.add_argument("--max-workers", type=int, default=4)
    args = ap.parse_args()

    if args.self_test:
        ok = True
        for name in ("validate_skill", "skill_hash", "render_mirror", "stale_mirrors", "sync_mirrors", "count_tokens", "build_report", "run_suite"):
            if not hasattr(sys.modules[__name__], name):
                print(f"✗ missing {name}"); ok = False
        print("✓ self-test passed" if ok else "✗ self-test failed")
        return EXIT_OK if ok else EXIT_TEST_FAIL

    if args.sync:
        src_root = HERE.parent
        dst_root = Path(args.target).resolve() if args.target else src_root
        skill_text = load_skill_text(src_root, args.skill_path)
        issues = validate_skill(skill_text)
        errors = [m for s, m in issues if s == "error"]
        for sev, msg in issues:
            print(f"[{sev}] {msg}")
        if errors:
            return EXIT_SKILL_INVALID
        stale = stale_mirrors(skill_text, dst_root)
        if args.check:
            if stale:
                print(f"stale mirrors ({len(stale)}): {', '.join(stale)}")
                return EXIT_STALE_MIRRORS
            print("mirrors up to date")
            return EXIT_OK
        if args.detect:
            agent_map_path = HERE / "agent-map.json"
            agent_map = {}
            if agent_map_path.exists():
                try:
                    agent_map = json.loads(agent_map_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
            sigs = agent_map.get("detection_signatures", {})
            found = []
            for agent, patterns in sigs.items():
                for pat in patterns:
                    if (dst_root / pat).exists():
                        found.append(agent); break
            # write only detected + universal
            written = []
            path = dst_root / "AGENTS.md"
            path.write_text(render_mirror("copy", skill_text), encoding="utf-8", newline="\n"); written.append("AGENTS.md")
            agent_specific = agent_map.get("agent_specific", {})
            for agent in found:
                for rel, spec in agent_specific.get(agent, {}).items():
                    p = dst_root / rel; p.parent.mkdir(parents=True, exist_ok=True)
                    if spec.get("kind") == "import":
                        p.write_text(spec.get("line", "@AGENTS.md") + "\n", encoding="utf-8", newline="\n")
                    else:
                        p.write_text(render_mirror(spec.get("kind", "copy"), skill_text), encoding="utf-8", newline="\n")
                    written.append(rel)
        else:
            written = sync_mirrors(skill_text, dst_root)
        print(f"✓ synced {len(written)} mirrors: {', '.join(written)}")
        if args.prompt_cache:
            artifacts = prompt_cache_artifacts(count_tokens(skill_text), args.prompt_cache_ttl, root)
            print(f"✓ prompt cache artifacts written (prefix {artifacts['skill_prefix_tokens']} tokens, ttl {artifacts['ttl']})")
        return EXIT_OK

    if args.self_improve:
        root = HERE.parent
        report_path = root / args.report
        if not report_path.exists():
            print(f"✗ no report at {report_path}; run the harness first to generate skill_report.json")
            return EXIT_TEST_FAIL
        report = json.loads(report_path.read_text(encoding="utf-8"))
        cut_list = report.get("cut_list", [])
        if not cut_list:
            print("✓ cut list clean — nothing to improve")
            return EXIT_OK
        skill_path = root / args.skill_path
        skill_text = skill_path.read_text(encoding="utf-8")
        added = []
        for c in cut_list:
            tid = c["test_id"]; reason = c.get("reason", "")
            fix = regression_fix(tid, reason)
            if fix and fix not in skill_text:
                skill_text += f"\n\n## AUTO-FIX: {tid}\n{fix}\n"
                added.append((tid, fix))
        if added:
            skill_path.write_text(skill_text, encoding="utf-8", newline="\n")
            print(f"✓ self-improved: added {len(added)} rule(s) to {args.skill_path}")
            for tid, fix in added:
                print(f"  {tid}: {fix.splitlines()[0] if fix else ''}")
            print("  Re-run the harness to verify the cut list is clean.")
        else:
            print("✓ no new rules needed (all fixes already present)")
        return EXIT_OK

    root = HERE.parent
    skill_text = load_skill_text(root, args.skill_path)
    issues = validate_skill(skill_text)
    errors = [m for s, m in issues if s == "error"]
    for sev, msg in issues:
        print(f"[{sev}] {msg}")
    if errors:
        return EXIT_SKILL_INVALID

    cfg = dict(DEFAULTS)
    cfg.update({
        "_skill_path": args.skill_path,
        "_skill_text": skill_text,
        "_skill_tokens": count_tokens(skill_text),
        "_skill_chars": len(skill_text),
        "_skill_hash": skill_hash(skill_text),
        "baseline_prompt": args.baseline_prompt,
        "_baseline_source": "empty" if not args.baseline_prompt else "custom",
        "prompt_cache": args.prompt_cache,
        "prompt_cache_ttl": args.prompt_cache_ttl,
        "context_bill": args.context_bill,
        "context_budget_tokens": args.context_budget_tokens,
        "ab": True,
        "parallel": args.parallel,
        "max_workers": args.max_workers,
    })

    # Context bill enforcement: fail if the skill prefix exceeds the token budget.
    if cfg["context_bill"]:
        bill_tokens = cfg["_skill_tokens"]
        budget = cfg["context_budget_tokens"]
        if bill_tokens > budget:
            print(f"✗ CONTEXT BILL FAIL: skill prefix {bill_tokens} tokens exceeds budget {budget} tokens.")
            print(f"  Trim {bill_tokens - budget} tokens from {args.skill_path} or raise --context-budget.")
            return EXIT_TEST_FAIL
        print(f"✓ context bill ok: skill prefix {bill_tokens} tokens (budget {budget})")

    skills = select_skills(args.skills)
    suite = [t for t in TEST_SUITE if (args.tests is None or t.id in args.tests.split(","))]

    provider = args.provider
    model = args.model or (PROVIDERS[provider].get("default_model") if "default_model" in PROVIDERS[provider] else None)
    client = make_client(provider, PROVIDERS, model=model or "mock", api_key=args.api_key, base_url=args.base_url)

    judge_client = None
    if args.eval_mode:
        judge_model = args.judge_model or model
        judge_client = make_client(provider, PROVIDERS, model=judge_model or "mock", api_key=args.api_key, base_url=args.base_url)
        print(f"✓ eval mode: judge model {judge_model or 'mock'}")

    stale = stale_mirrors(skill_text, root)
    cfg["_stale_mirrors"] = stale
    if stale:
        print(f"⚠ stale mirrors ({len(stale)}): run --sync to refresh: {', '.join(stale[:6])}{'...' if len(stale) > 6 else ''}")

    # Build per-skill system prompts: core operator + specialist block
    specialist_blocks = {name: load_specialist(name) for name in discover_skills()}

    outcomes_all = []
    for skill_name in skills:
        if skill_name == "operator":
            system = skill_text
            label = "operator (core)"
        else:
            block = specialist_blocks.get(skill_name, "")
            system = skill_text + "\n\n# SPECIALIST: " + skill_name.upper() + "\n" + block
            label = skill_name
        cfg_run = dict(cfg)
        cfg_run["_skill_path"] = f"{args.skill_path} + {skill_name}"
        print(f"\n### Skill: {label}")
        outcomes = run_suite(client, suite, system, args.baseline_prompt, cfg_run, args.verbose,
                             judge_client=judge_client, eval_mode=args.eval_mode)
        outcomes_all.extend(outcomes)

    if args.gate:
        if args.gate != "all" and args.gate not in skills:
            print(f"✗ gate: unknown skill {args.gate!r}; known: operator, {', '.join(discover_skills())}")
            return EXIT_TEST_FAIL
        errs = [(o.test.id, o.skill.error) for o in outcomes_all if o.skill.error]
        fails = [(o.test.id, [c.name for c in o.skill.checks if not c.passed])
                 for o in outcomes_all if not o.skill.error and not o.skill.passed]
        for tid, err in errs:
            print(f"  ⛔ {tid}: {err}")
        for tid, checks in fails:
            print(f"  ✗ {tid}: failed checks: {', '.join(checks)}")
        if not errs and not fails:
            print(f"✓ GATE PASS: {len(outcomes_all)}/{len(outcomes_all)} skill-mode runs green")
            return EXIT_OK
        print(f"✗ GATE FAIL: {len(errs) + len(fails)} of {len(outcomes_all)} runs not green")
        return EXIT_TEST_FAIL

    report = build_report(outcomes_all, cfg, client, compact=False)
    report_path = root / args.report
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n{'═' * 72}")
    print(f"  REPORT -> {report_path}")
    print(f"  verdict: {report['summary']['verdict']}")
    print(f"  skill: {report['summary']['skill_pass']}  ({report['summary']['skill_pass_rate']})  "
          f"out-tok: {report['summary']['skill_output_tokens']}")
    if report["summary"].get("inconclusive"):
        print("  cut list: n/a - inconclusive run (all calls errored)")
    elif report["cut_list"]:
        print(f"  CUT LIST ({len(report['cut_list'])} regressions):")
        for c in report["cut_list"]:
            print(f"    - {c['test_id']} {c['test_name']}: {c['reason']} (tokens {c['tokens_delta']:+d})")
    else:
        print("  cut list: clean (no regressions)")
    print(f"{'═' * 72}")
    return EXIT_OK if report["summary"]["verdict"].startswith("skill wins") else EXIT_TEST_FAIL

if __name__ == "__main__":
    raise SystemExit(main())



