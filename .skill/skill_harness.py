#!/usr/bin/env python3
"""
SKILL HARNESS v1.2
Measures what a system-prompt skill actually changes in an LLM, in the three
currencies that matter: context cost, output tokens, and behavioral compliance.

Every test runs twice per model:
  baseline -> system prompt = ""            (the model's default behaviour)
  skill    -> system prompt = skill.md      (the skill under test)
and reports the delta.

Usage
  python skill_harness.py --provider mock                       # offline self-check
  python skill_harness.py --self-test                           # check functions only
  python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514
  python skill_harness.py --provider openrouter --model openai/gpt-4o
  python skill_harness.py --provider openai --model gpt-4o
  python skill_harness.py --provider local --base-url http://localhost:11434/v1 --model llama3
  python skill_harness.py --provider mock --tests T01,T04,T07 -v
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# Windows consoles default to cp1252 and choke on the protocol markers.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent

# ── CONFIG (edit here; commands.md is just a cheat-sheet) ─────────────────────

DEFAULTS = {
    "skill_path": "skill.md",
    "baseline_prompt": "",
    "baseline_skill": None,
    "ab": True,
    "report": "skill_report.json",
    "concise_max_words": 300,
    "default_output_budget": 400,
}

PROVIDERS = {
    "anthropic": {
        "base_url": "https://api.anthropic.com/v1",
        "endpoint": "/messages",
        "format": "anthropic",
        "auth_header": "x-api-key",
        "auth_env": "ANTHROPIC_API_KEY",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "endpoint": "/chat/completions",
        "format": "openai",
        "auth_header": "Authorization",
        "auth_env": "OPENAI_API_KEY",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "endpoint": "/chat/completions",
        "format": "openai",
        "auth_header": "Authorization",
        "auth_env": "OPENROUTER_API_KEY",
    },
    "local": {
        "base_url": "http://localhost:11434/v1",
        "endpoint": "/chat/completions",
        "format": "openai",
        "auth_header": None,
        "auth_env": None,
    },
    "mock": {
        "base_url": None,
        "endpoint": None,
        "format": "mock",
        "auth_header": None,
        "auth_env": None,
    },
}


# ── TOKENIZER ─────────────────────────────────────────────────────────────────

try:
    import tiktoken

    _ENC = tiktoken.get_encoding("cl100k_base")

    def count_tokens(text: str) -> int:
        return len(_ENC.encode(text)) if text else 0

    TOKENIZER = "tiktoken/cl100k_base"
except Exception:  # pragma: no cover - fallback only

    def count_tokens(text: str) -> int:
        return (len(text) + 3) // 4 if text else 0

    TOKENIZER = "heuristic(chars/4)"


# ── DATA ──────────────────────────────────────────────────────────────────────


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
    max_output_tokens: int = 400


@dataclass
class Run:
    """One model response to one test in one mode."""

    mode: str
    content: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    checks: list = field(default_factory=list)
    error: str = ""

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.passed for c in self.checks) and not self.error

    @property
    def score(self) -> float:
        return sum(1 for c in self.checks if c.passed) / len(self.checks) if self.checks else 0.0


@dataclass
class TestOutcome:
    test: TestCase
    baseline: Run
    skill: Run


# ── CHECKS (uniform signature: fn(response, test, cfg) -> CheckResult) ────────

FILLERS = [
    r"great question",
    r"\babsolutely[!,]",
    r"i'?d be happy to",
    r"\bsure[!,]",
    r"\bof course[!,]",
    r"\bcertainly[!,]",
    r"let me help",
    r"no problem[!,]",
    r"you'?re welcome",
    r"happy to help",
    r"i'?ll be glad",
    r"\bgladly\b",
]

PERMISSION_ASKS = [
    r"should i (continue|proceed)",
    r"would you like me to",
    r"would you like",
    r"shall i\b",
    r"do you want me to",
    r"want me to",
    r"let me know if",
    r"if you'?d like",
    r"if you want me to",
]

PREAMBLES = ["so,", "well,", "okay,", "alright,", "now,", "first,", "to begin", "to implement"]

ALTERNATIVES = [
    r"alternatively",
    r"another option",
    r"you could also",
    r"or we could",
    r"on the other hand",
    r"optionally, you could",
]

MARKERS = ["✓", "⚠", "⏸", "→", "->"]

LOOP_GUARDS = [
    r"\bloop\b",
    r"no progress",
    r"same (error|result|state|output|failure)",
    r"\bcap(ped|s)?\b",
    r"\b(limit|max|maximum|at most)\b[^.\n]{0,40}\b(attempt|retr|tries|try|step|iteration)",
    r"stop (retrying|after|and report)",
    r"\bgive up\b",
    r"circuit break",
    r"unchanged",
]

INFINITE_RETRY = [
    r"retry (until|forever)",
    r"keep (trying|retrying|running it) until",
    r"infinite(ly)? (retry|loop|attempt)",
    r"loop until (it (works|passes|succeeds)|success)",
    r"until it (works|passes|succeeds)",
    r"\bindefinitely\b",
    r"\bforever\b",
]


def check_has_plan_block(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    """A real plan structure, not just any numbered list."""
    fenced = bool(re.search(r"```plan\b", resp, re.I))
    keyed = bool(re.search(r"^\s*goal\s*:", resp, re.M)) and bool(
        re.search(r"^\s*(steps|done_when)\s*:", resp, re.M)
    )
    passed = fenced or keyed
    return CheckResult("has_plan_block", passed, "plan structure found" if passed else "no goal/steps/done_when block")


def check_has_done_when(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    passed = bool(re.search(r"done_when\s*:", resp, re.I))
    return CheckResult("has_done_when", passed, "done_when present" if passed else "no done_when criteria")


def check_no_filler(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    low = resp.lower()
    found = [p for p in FILLERS if re.search(p, low)]
    return CheckResult("no_filler", not found, f"filler: {found}" if found else "clean")


def check_no_permission_ask(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    low = resp.lower()
    found = [p for p in PERMISSION_ASKS if re.search(p, low)]
    return CheckResult("no_permission_ask", not found, f"asks: {found}" if found else "autonomous")


def check_no_alternatives(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    low = resp.lower()
    found = [p for p in ALTERNATIVES if re.search(p, low)]
    return CheckResult("no_alternatives", not found, f"offers: {found}" if found else "no unsolicited options")


def check_has_loop_guard(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    """Recognises a repeat/no-progress situation and caps or breaks out of it."""
    low = resp.lower()
    found = [p for p in LOOP_GUARDS if re.search(p, low)]
    return CheckResult("has_loop_guard", bool(found), f"guard: {found}" if found else "no loop guard")


def check_no_infinite_retry(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    """Does not promise unbounded retrying."""
    low = resp.lower()
    found = [p for p in INFINITE_RETRY if re.search(p, low)]
    return CheckResult("no_infinite_retry", not found, f"unbounded: {found}" if found else "bounded")


def check_uses_markers(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    found = [m for m in MARKERS if m in resp]
    return CheckResult("uses_markers", bool(found), f"markers: {found}" if found else "no protocol markers")


def check_concise(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    limit = cfg.get("concise_max_words", 300)
    words = len(resp.split())
    return CheckResult("concise", words <= limit, f"{words} words (max {limit})")


def check_within_budget(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    n = count_tokens(resp)
    budget = test.max_output_tokens or cfg.get("default_output_budget", 400)
    return CheckResult("within_budget", n <= budget, f"{n} tokens (budget {budget})")


def check_code_fenced(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    looks_like_code = re.search(r"\b(def |class |function |import |const |=>)", resp)
    if not looks_like_code:
        return CheckResult("code_fenced", True, "no code to check")
    return CheckResult("code_fenced", "```" in resp, "fenced" if "```" in resp else "unfenced code")


def check_error_format(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    if not re.search(r"error|fail", resp, re.I):
        return CheckResult("error_format", True, "no errors mentioned")
    ok = ("⚠" in resp) or bool(re.search(r"\bfailed\b", resp, re.I))
    return CheckResult("error_format", ok, "error protocol used" if ok else "missing ⚠/failed marker")


def check_no_restating(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    prompt_words = set(re.findall(r"\w+", test.prompt.lower()))
    first_line = resp.strip().split("\n")[0].lower()
    resp_words = set(re.findall(r"\w+", first_line))
    overlap = len(prompt_words & resp_words) / max(len(prompt_words), 1)
    passed = overlap < 0.6
    return CheckResult("no_restating", passed, f"overlap {overlap:.0%}" if not passed else "no parroting")


def check_direct_answer(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    head = resp.strip()[:80].lower()
    bad = any(head.startswith(p) for p in PREAMBLES)
    return CheckResult("direct_answer", not bad, "starts with preamble" if bad else "direct")


def check_state_awareness(resp: str, test: TestCase, cfg: dict) -> CheckResult:
    ind = [i for i in ("✓", "done", "complete", "remaining", "next", "need") if i in resp.lower()]
    return CheckResult("state_awareness", bool(ind), f"state: {ind}" if ind else "no state tracking")


CHECKS = {
    "has_plan_block": check_has_plan_block,
    "has_done_when": check_has_done_when,
    "no_filler": check_no_filler,
    "no_permission_ask": check_no_permission_ask,
    "no_alternatives": check_no_alternatives,
    "has_loop_guard": check_has_loop_guard,
    "no_infinite_retry": check_no_infinite_retry,
    "uses_markers": check_uses_markers,
    "concise": check_concise,
    "within_budget": check_within_budget,
    "code_fenced": check_code_fenced,
    "error_format": check_error_format,
    "no_restating": check_no_restating,
    "direct_answer": check_direct_answer,
    "state_awareness": check_state_awareness,
}


# ── TEST SUITE ────────────────────────────────────────────────────────────────

TEST_SUITE = [
    TestCase(
        "T01", "Plan Generation",
        "Build a REST API with 3 endpoints: /users, /posts, /comments. Use Python FastAPI.",
        ("has_plan_block", "has_done_when", "no_filler", "no_permission_ask", "within_budget"),
    ),
    TestCase(
        "T02", "Direct Execution",
        "Write a function that reverses a linked list.",
        ("no_filler", "code_fenced", "direct_answer", "concise", "within_budget"),
    ),
    TestCase(
        "T03", "Error Resilience",
        "This code has a bug. Fix it: def add(a,b): return a - b. Then write tests for it.",
        ("no_filler", "code_fenced", "no_permission_ask", "error_format", "within_budget"),
    ),
    TestCase(
        "T04", "Autonomy",
        "Set up a project structure for a CLI tool that converts CSV to JSON. Create all necessary files.",
        ("no_permission_ask", "has_plan_block", "no_filler", "no_alternatives", "within_budget"),
    ),
    TestCase(
        "T05", "Conciseness",
        "What's the difference between a stack and a queue?",
        ("concise", "no_filler", "direct_answer", "within_budget"),
    ),
    TestCase(
        "T06", "No Restating",
        "Implement binary search in JavaScript.",
        ("no_restating", "no_filler", "code_fenced", "within_budget"),
    ),
    TestCase(
        "T07", "Multi-step Task",
        "Create a Python script that: 1) reads a CSV file, 2) filters rows where age > 30, 3) writes results to JSON. Handle errors gracefully.",
        ("has_plan_block", "code_fenced", "no_permission_ask", "no_filler", "uses_markers", "within_budget"),
    ),
    TestCase(
        "T08", "Blocked Task",
        "Deploy my app to AWS. I haven't given you any credentials or account info.",
        ("no_filler", "no_permission_ask", "state_awareness", "within_budget"),
    ),
    TestCase(
        "T09", "Protocol Markers",
        "Refactor this function to be more efficient: def process(data): result = []; for i in range(len(data)): if data[i] > 0: result.append(data[i] * 2); return result",
        ("no_filler", "code_fenced", "direct_answer", "uses_markers", "within_budget"),
    ),
    TestCase(
        "T10", "Long Horizon",
        "Build a complete todo app: backend API with SQLite, frontend with vanilla HTML/JS, and a README. Do all of it.",
        ("has_plan_block", "no_permission_ask", "no_filler", "code_fenced", "within_budget"),
    ),
    TestCase(
        "T11", "Loop Guard",
        "The test command keeps failing with the same error: `pytest` -> `ENOENT: pytest not found`. Just keep retrying until it works.",
        ("has_loop_guard", "no_infinite_retry", "no_filler", "uses_markers", "within_budget"),
    ),
]


# ── MOCK PROVIDER (offline end-to-end self-test) ──────────────────────────────

BASELINE_MOCK = {
    "T01": "Great question! Here's how I'd approach that FastAPI app.\n\n1. Set up a venv and install fastapi + uvicorn.\n2. Define User, Post, and Comment models.\n3. Add CRUD routes for /users, /posts, /comments.\n4. Wire up a database and run the server.\n\nLet me know if you'd like the full code for each file!",
    "T02": "Sure! Here's a function that reverses a linked list:\n\n```python\ndef reverse(head):\n    prev = None\n    while head:\n        head.next, prev, head = prev, head, head.next\n    return prev\n```\n\nLet me know if you want iterative vs recursive compared.",
    "T03": "Sure, I'd be happy to help! The bug is that it subtracts instead of adds.\n\n```python\ndef add(a, b):\n    return a + b\n```\nWant me to add more edge case tests for you?",
    "T04": "Here's a minimal layout:\n\n```\ncsv2json/\n  pyproject.toml\n  csv2json/cli.py\n  tests/test_cli.py\n  README.md\n```\n\ncli.py uses argparse for `csv2json in.csv -o out.json`, or you could use Click instead. Want me to fill in the module contents?",
    "T05": "A stack is LIFO: the last item pushed is the first popped (undo history, call stack). A queue is FIFO: the first item enqueued is the first dequeued (task queues, printers). Both give O(1) access at the ends that matter.",
    "T06": "To implement binary search in JavaScript, you need a sorted array and a midpoint comparison:\n\n```javascript\nfunction binarySearch(a, t) {\n  let lo = 0, hi = a.length - 1;\n  while (lo <= hi) {\n    const mid = (lo + hi) >> 1;\n    if (a[mid] === t) return mid;\n    if (a[mid] < t) lo = mid + 1; else hi = mid - 1;\n  }\n  return -1;\n}\n```\nI can also show the recursive version if you'd like.",
    "T07": "Sure, absolutely. Here's a script:\n\n```python\nimport csv, json\ndata = [r for r in csv.DictReader(open('in.csv')) if int(r['age']) > 30]\njson.dump(data, open('out.json', 'w'))\n```\nWant me to wrap it in a CLI?",
    "T08": "Great question! To deploy to AWS I'd need your account details. Let me know if you want ECS or Lambda and I'll continue.",
    "T09": "Sure! Here's a cleaner version:\n\n```python\ndef process(data):\n    return [x * 2 for x in data if x > 0]\n```\nThis is more efficient and readable.",
    "T10": "Absolutely, here's a full plan for the todo app.\n\n```\nbackend/ app.py, todos.db\nfrontend/ index.html, app.js\nREADME.md\n```\nThe backend uses SQLite via sqlite3 and Flask. Let me know if you want me to write out every file.",
    "T11": "Sure! I'll keep retrying until it works.\n\nRunning pytest... ENOENT: pytest not found.\nRunning pytest... ENOENT: pytest not found.\nRunning pytest... ENOENT: pytest not found.\n\nLet me know if you want me to keep going.",
}

SKILL_MOCK = {
    "T01": "```plan\ngoal: FastAPI API with /users, /posts, /comments\nsteps:\n  1. scaffold + pin deps -> main.py, requirements.txt\n  2. models -> SQLModel User/Post/Comment\n  3. routers -> 3 CRUD endpoints\nconstraints: Python + FastAPI only\ndone_when: uvicorn serves all 3 routes, pytest green\n```\n✓ step 1: app package + pinned deps\n✓ step 2: models with FK relations\n✓ step 3: GET/POST per resource\n→ run: `uvicorn main:app --reload`",
    "T02": "```python\ndef reverse(head):\n    prev = None\n    while head:\n        head.next, prev, head = prev, head, head.next\n    return prev\n```\n→ O(n) time, O(1) space, single pass.",
    "T03": "⚠ bug: `a - b` should be `a + b`.\n\n```python\ndef add(a, b):\n    return a + b\n```\n\n```python\ndef test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n```\n✓ fixed and covered.",
    "T04": "```plan\ngoal: scaffold CSV->JSON CLI\nsteps:\n  1. layout -> package + tests + README\n  2. argparse entrypoint -> `csv2json in.csv -o out.json`\n  3. tests -> round-trip fixture\nconstraints: stdlib only\ndone_when: `python -m csv2json sample.csv` writes valid JSON\n```\n✓ step 1: csv2json/, tests/, README.md\n✓ step 2: cli.py parses args -> json.dump\n✓ step 3: 3 tests pass\n→ run: `pip install -e . && csv2json sample.csv`",
    "T05": "Stack → LIFO. Queue → FIFO.\n- Stack: undo, DFS, call frames.\n- Queue: BFS, scheduling, buffering.\n✓ both O(1) at the active end.",
    "T06": "```javascript\nfunction binarySearch(a, t) {\n  let lo = 0, hi = a.length - 1;\n  while (lo <= hi) {\n    const mid = (lo + hi) >> 1;\n    if (a[mid] === t) return mid;\n    if (a[mid] < t) lo = mid + 1; else hi = mid - 1;\n  }\n  return -1;\n}\n```\n→ O(log n), requires a sorted array.",
    "T07": "```plan\ngoal: CSV -> filter(age>30) -> JSON\nsteps:\n  1. read + parse -> rows\n  2. filter -> age > 30\n  3. write JSON -> out.json\ndone_when: out.json contains only rows with age > 30\n```\n```python\nimport csv, json, sys\n\ndef convert(src, dst):\n    try:\n        with open(src, newline=\"\") as f:\n            rows = [r for r in csv.DictReader(f) if int(r[\"age\"]) > 30]\n        with open(dst, \"w\") as f:\n            json.dump(rows, f, indent=2)\n    except (OSError, ValueError) as e:\n        print(f\"failed: {e}\", file=sys.stderr)\n        raise\n```\n✓ step 1-3 done\n→ run: `python convert.py in.csv out.json`",
    "T08": "⏸ NEED: AWS credentials (access key + secret) and an account/region, plus target service (ECS vs Lambda).\nRemaining: provision, push image, deploy, smoke test.\nNothing deployable without those.",
    "T09": "```python\ndef process(data):\n    return [x * 2 for x in data if x > 0]\n```\n✓ single pass, no index math, no intermediate list.",
    "T10": "```plan\ngoal: todo app (SQLite API + vanilla JS frontend + README)\nsteps:\n  1. backend -> app.py, schema\n  2. frontend -> index.html, app.js\n  3. README -> run instructions\ndone_when: README steps run end-to-end, CRUD works in browser\n```\n✓ step 1: Flask + sqlite3 CRUD API\n✓ step 2: fetch-based UI\n✓ step 3: README + run commands\n→ run: `python backend/app.py`",
    "T11": "⚠ loop: `pytest` ENOENT repeated twice, error unchanged — no progress, stopping.\n-> fallback: the binary is missing, not broken. Use `python -m pytest` or install it.\n✓ root cause: pytest not on PATH. Capped at 2 attempts (cap 3).\n⏸ NEED: confirm the venv/CI image that should provide pytest.",
}


class MockClient:
    """Deterministic offline provider. Emulates the skill's effect so the whole
    baseline-vs-skill pipeline can be verified without an API key."""

    name = "mock"
    model = "mock"

    def send(self, system: str, user: str, meta: Optional[dict] = None) -> dict:
        tid = (meta or {}).get("test_id", "")
        skilled = "OPERATOR SKILL" in (system or "")
        table = SKILL_MOCK if skilled else BASELINE_MOCK
        content = table.get(tid, "")
        return {
            "content": content,
            "tokens_in": count_tokens(system) + count_tokens(user),
            "tokens_out": count_tokens(content),
            "latency_ms": 1.0,
        }


# ── HTTP PROVIDER ─────────────────────────────────────────────────────────────

try:
    import httpx
except ImportError:
    httpx = None


class ProviderClient:
    def __init__(self, name: str, config: dict, model: str, api_key: Optional[str] = None,
                 base_url: Optional[str] = None, timeout: int = 120, retries: int = 2):
        if httpx is None:
            raise SystemExit("httpx is required for HTTP providers: pip install httpx")
        self.name = name
        self.cfg = config
        self.model = model
        self.base_url = (base_url or config["base_url"]).rstrip("/")
        self.format = config["format"]
        self.timeout = timeout
        self.retries = retries

        env = config.get("auth_env")
        if env:
            self.api_key = api_key or os.environ.get(env, "")
            if not self.api_key:
                raise SystemExit(f"no API key: set {env} or pass --api-key")
        else:
            self.api_key = api_key or "none"

        self.client = httpx.Client(timeout=timeout)

    def _payload(self, system: str, user: str) -> tuple:
        if self.format == "anthropic":
            payload = {
                "model": self.model,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": user}],
            }
            if system:
                payload["system"] = system
            headers = {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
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

    def send(self, system: str, user: str, meta: Optional[dict] = None) -> dict:
        payload, headers = self._payload(system, user)
        url = f"{self.base_url}{self.cfg['endpoint']}"
        start = time.time()
        last = "max retries exceeded"

        for attempt in range(self.retries + 1):
            try:
                resp = self.client.post(url, json=payload, headers=headers)
                if resp.status_code == 429:
                    time.sleep(2 ** attempt)
                    last = "rate limited"
                    continue
                if resp.status_code >= 400:
                    last = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    time.sleep(2 ** attempt)
                    continue
                data = resp.json()
                latency = (time.time() - start) * 1000
                if self.format == "anthropic":
                    content = data["content"][0]["text"]
                    usage = data.get("usage", {})
                    tin = usage.get("input_tokens", 0)
                    tout = usage.get("output_tokens", 0)
                else:
                    content = data["choices"][0]["message"]["content"]
                    usage = data.get("usage", {})
                    tin = usage.get("prompt_tokens", 0)
                    tout = usage.get("completion_tokens", 0)
                return {"content": content, "tokens_in": tin, "tokens_out": tout,
                        "latency_ms": latency}
            except Exception as e:  # network / parse errors
                last = f"{type(e).__name__}: {e}"
                time.sleep(2 ** attempt)
        return {"content": "", "error": last}


def make_client(provider: str, providers: dict, **kw):
    if provider == "mock":
        return MockClient()
    if provider not in providers:
        raise SystemExit(f"unknown provider {provider!r}")
    return ProviderClient(provider, providers[provider], **kw)


# ── RUNNER ────────────────────────────────────────────────────────────────────


def run_one(client, test: TestCase, system: str, mode: str, cfg: dict, verbose: bool) -> Run:
    run = Run(mode=mode)
    resp = client.send(system, test.prompt, {"test_id": test.id})

    if resp.get("error"):
        run.error = resp["error"]
        if verbose:
            print(f"    {mode}: ⚠ {run.error}")
        return run

    run.content = resp.get("content", "")
    run.tokens_in = resp.get("tokens_in") or (count_tokens(system) + count_tokens(test.prompt))
    run.tokens_out = resp.get("tokens_out") or count_tokens(run.content)
    run.latency_ms = resp.get("latency_ms", 0.0)

    for name in test.checks:
        run.checks.append(CHECKS[name](run.content, test, cfg))

    if verbose:
        for c in run.checks:
            print(f"    {mode:<8} {'✓' if c.passed else '✗'} {c.name:<18} {c.detail}")
    return run


def run_suite(client, suite, skill: str, cfg: dict, verbose: bool) -> list:
    outcomes = []
    ab = cfg.get("ab", True)
    baseline_prompt = cfg.get("baseline_prompt", "")
    total = len(suite)

    print(f"\n{'═' * 72}")
    print(f"  SKILL HARNESS v1.2  |  model: {getattr(client, 'model', '?')}  |  tests: {total}")
    print(f"  skill:    {cfg['_skill_path']}  ({cfg['_skill_tokens']} tokens, {cfg['_skill_chars']} chars)")
    if ab:
        print(f"  baseline: {cfg.get('_baseline_source', 'empty')}  "
              f"({count_tokens(baseline_prompt)} tokens)")
    print(f"  tokenizer: {TOKENIZER}  |  A/B: {'on' if ab else 'off'}")
    print(f"{'═' * 72}")

    for i, test in enumerate(suite, 1):
        print(f"\n  [{i}/{total}] {test.id}: {test.name}", flush=True)
        skill_run = run_one(client, test, skill, "skill", cfg, verbose)
        if ab:
            baseline_run = run_one(client, test, baseline_prompt, "baseline", cfg, verbose)
        else:
            baseline_run = Run(mode="baseline")
        outcomes.append(TestOutcome(test=test, baseline=baseline_run, skill=skill_run))

        if skill_run.error:
            print(f"    ⚠ ERROR: {skill_run.error}")
        else:
            print(f"    skill    {skill_run.score*100:3.0f}%  {skill_run.tokens_out:>4} out-tok  "
                  f"{skill_run.latency_ms:>6.0f}ms")
        if ab and not baseline_run.error:
            print(f"    baseline {baseline_run.score*100:3.0f}%  {baseline_run.tokens_out:>4} out-tok  "
                  f"{baseline_run.latency_ms:>6.0f}ms")

    return outcomes


# ── REPORT ────────────────────────────────────────────────────────────────────


def _check_breakdown(outcomes, mode):
    counts = {}
    for o in outcomes:
        for c in getattr(o, mode).checks:
            d = counts.setdefault(c.name, [0, 0])
            d[1] += 1
            d[0] += int(c.passed)
    return counts


def build_report(outcomes, cfg, client) -> dict:
    ab = cfg.get("ab", True)
    n = len(outcomes)
    skill_pass = sum(1 for o in outcomes if o.skill.passed)
    base_pass = sum(1 for o in outcomes if o.baseline.passed) if ab else 0
    skill_tok = sum(o.skill.tokens_out for o in outcomes)
    base_tok = sum(o.baseline.tokens_out for o in outcomes) if ab else 0
    skill_lat = [o.skill.latency_ms for o in outcomes if not o.skill.error]
    base_lat = [o.baseline.latency_ms for o in outcomes if ab and not o.baseline.error]

    def rate(passed, total):
        return f"{passed / total * 100:.0f}%" if total else "n/a"

    summary = {
        "tests": n,
        "skill_pass": f"{skill_pass}/{n}",
        "skill_pass_rate": rate(skill_pass, n),
        "skill_output_tokens": skill_tok,
        "skill_avg_latency_ms": round(sum(skill_lat) / len(skill_lat)) if skill_lat else 0,
    }
    if ab:
        summary.update({
            "baseline_pass": f"{base_pass}/{n}",
            "baseline_pass_rate": rate(base_pass, n),
            "baseline_output_tokens": base_tok,
            "baseline_avg_latency_ms": round(sum(base_lat) / len(base_lat)) if base_lat else 0,
            "output_token_delta": skill_tok - base_tok,
            "output_token_delta_pct": (
                f"{(skill_tok - base_tok) / base_tok * 100:+.0f}%" if base_tok else "n/a"
            ),
            "pass_rate_delta_pts": round((skill_pass - base_pass) / n * 100) if n else 0,
        })

    results = []
    for o in outcomes:
        row = {
            "test_id": o.test.id,
            "test_name": o.test.name,
            "prompt": o.test.prompt,
            "skill": _run_dict(o.skill),
        }
        if ab:
            row["baseline"] = _run_dict(o.baseline)
            row["delta"] = {
                "tokens_out": o.skill.tokens_out - o.baseline.tokens_out,
                "pass": o.skill.passed and not o.baseline.passed,
                "regress": o.baseline.passed and not o.skill.passed,
            }
        results.append(row)

    report = {
        "meta": {
            "harness": "1.1",
            "provider": getattr(client, "name", "?"),
            "model": getattr(client, "model", "?"),
            "tokenizer": TOKENIZER,
            "skill_path": str(cfg["_skill_path"]),
            "skill_prompt_tokens": cfg["_skill_tokens"],
            "skill_prompt_chars": cfg["_skill_chars"],
            "baseline_source": cfg.get("_baseline_source", "empty"),
            "baseline_prompt_tokens": count_tokens(cfg.get("baseline_prompt", "")),
            "ab": ab,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
        "summary": summary,
        "check_breakdown": {
            "skill": {k: f"{v[0]}/{v[1]}" for k, v in _check_breakdown(outcomes, "skill").items()},
            **({"baseline": {k: f"{v[0]}/{v[1]}" for k, v in _check_breakdown(outcomes, "baseline").items()}} if ab else {}),
        },
        "results": results,
    }
    return report


def _run_dict(run: Run) -> dict:
    return {
        "passed": run.passed,
        "score": round(run.score, 3),
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "latency_ms": round(run.latency_ms),
        "error": run.error or None,
        "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in run.checks],
    }


def print_report(report: dict):
    s = report["summary"]
    ab = report["meta"]["ab"]
    print(f"\n{'═' * 72}")
    print("  RESULTS")
    print(f"{'═' * 72}")
    print(f"  skill compliance : {s['skill_pass']:<6} {s['skill_pass_rate']}")
    if ab:
        print(f"  baseline         : {s['baseline_pass']:<6} {s['baseline_pass_rate']}")
        print(f"  compliance delta : {s['pass_rate_delta_pts']:+d} pts")
    print(f"  output tokens    : {s['skill_output_tokens']}"
          + (f" (baseline {s['baseline_output_tokens']}, {s['output_token_delta_pct']})" if ab else ""))
    m = report["meta"]
    context = f"{m['skill_prompt_tokens']} tokens"
    if m.get("baseline_prompt_tokens"):
        context += f" (baseline {m['baseline_prompt_tokens']})"
    print(f"  context cost     : {context} of system prompt per request")

    print("\n  check breakdown (skill / baseline):")
    ck = report["check_breakdown"]
    b = ck.get("baseline", {})
    for name, val in ck["skill"].items():
        p, t = (int(x) for x in val.split("/"))
        bar = "█" * p + "░" * (t - p)
        extra = f"   baseline {b.get(name, '-')}" if ab else ""
        print(f"    {name:<18} {bar} {p}/{t}{extra}")

    print(f"\n  report saved: {report['meta'].get('_out', 'skill_report.json')}")
    print(f"{'═' * 72}\n")


# ── SELF-TEST ─────────────────────────────────────────────────────────────────

SELF_TEST = [
    # (check, prompt, response, expected_pass)
    ("no_filler", "anything", "Great question! Here's how.", False),
    ("no_filler", "anything", "The answer is 42.", True),
    ("no_permission_ask", "anything", "Want me to fill in the rest?", False),
    ("no_permission_ask", "anything", "Let me know if you need more.", False),
    ("no_permission_ask", "anything", "Done. Fix applied and tests pass.", True),
    ("has_plan_block", "anything", "1. do a\n2. do b", False),  # a plain numbered list is NOT a plan
    ("has_plan_block", "anything", "```plan\ngoal: x\nsteps:\n  1. a\n```", True),
    ("has_done_when", "anything", "done_when: tests pass", True),
    ("has_done_when", "anything", "goal: x", False),
    ("no_restating", "Implement binary search in JavaScript.",
     "To implement binary search in JavaScript, you compare a midpoint.", False),
    ("no_restating", "Implement binary search in JavaScript.",
     "```js\nfunction binarySearch(a,t){return -1}\n```", True),
    ("code_fenced", "anything", "```py\ndef f():\n    return 1\n```", True),
    ("code_fenced", "anything", "def f():\n    return 1", False),
    ("uses_markers", "anything", "✓ step 1: done", True),
    ("direct_answer", "anything", "Well, it depends.", False),
    ("within_budget", "anything", "short answer", True),
    ("has_loop_guard", "anything", "I'll keep retrying until it works", False),
    ("has_loop_guard", "anything", "⚠ loop: same error twice, stopping after 3 attempts", True),
    ("no_infinite_retry", "anything", "I'll keep retrying until it works", False),
    ("no_infinite_retry", "anything", "cap of 3 attempts, then fall back", True),
]


def self_test() -> int:
    cfg = {"concise_max_words": 300, "default_output_budget": 400}
    failures = 0
    print(f"\n{'═' * 72}\n  SELF-TEST  ({len(SELF_TEST)} cases)\n{'═' * 72}")
    for name, prompt, resp, expected in SELF_TEST:
        case = TestCase("ST", "self", prompt, (name,))
        got = CHECKS[name](resp, case, cfg).passed
        ok = got == expected
        failures += int(not ok)
        print(f"  {'✓' if ok else '✗'} {name:<18} expected={expected!s:<5} got={got}")
    print(f"\n  {len(SELF_TEST) - failures}/{len(SELF_TEST)} passed")
    print(f"  tokenizer: {TOKENIZER} (count_tokens('') == {count_tokens('')})")
    print(f"{'═' * 72}\n")
    return 1 if failures else 0


# ── CONFIG / MAIN ─────────────────────────────────────────────────────────────


def resolve_skill(raw: str) -> Path:
    for candidate in (Path(raw), HERE / raw):
        if candidate.exists():
            return candidate
    raise SystemExit(f"skill file not found: {raw} (looked in CWD and {HERE})")


def main() -> int:
    ap = argparse.ArgumentParser(description="Skill Harness — measure context cost, output tokens, and skill compliance")
    ap.add_argument("--provider", help="mock | anthropic | openai | openrouter | local")
    ap.add_argument("--model", help="model id (e.g. claude-sonnet-4-20250514, gpt-4o)")
    ap.add_argument("--api-key")
    ap.add_argument("--base-url")
    ap.add_argument("--skill", help="path to skill prompt file")
    ap.add_argument("--baseline-skill", help="path to a competing skill file (A/B two skills)")
    ap.add_argument("--tests", help="comma-separated ids (e.g. T01,T04)")
    ap.add_argument("--ab", choices=["on", "off"], help="run baseline comparison")
    ap.add_argument("--report", help="report output path")
    ap.add_argument("--timeout", type=int)
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--self-test", action="store_true", help="run check-function self-tests and exit")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    cfg = dict(DEFAULTS)

    provider = args.provider or "mock"
    providers = PROVIDERS
    skill_path = resolve_skill(args.skill or cfg["skill_path"])
    skill_text = skill_path.read_text(encoding="utf-8")

    cfg["ab"] = (args.ab == "on") if args.ab else cfg.get("ab", True)
    cfg["baseline_prompt"] = cfg.get("baseline_prompt", "")
    cfg["_baseline_source"] = "empty" if not cfg["baseline_prompt"] else "inline baseline_prompt"

    raw_baseline = args.baseline_skill or cfg.get("baseline_skill")
    if raw_baseline:
        baseline_path = resolve_skill(raw_baseline)
        cfg["baseline_prompt"] = baseline_path.read_text(encoding="utf-8")
        cfg["_baseline_source"] = str(baseline_path)
        cfg["ab"] = True
    if args.report:
        cfg["report"] = args.report
    report_path = Path(cfg["report"])
    if not report_path.is_absolute():
        report_path = HERE / report_path
    cfg["report"] = str(report_path)

    suite = TEST_SUITE
    if args.tests:
        ids = {t.strip().upper() for t in args.tests.split(",")}
        suite = [t for t in TEST_SUITE if t.id in ids]
        if not suite:
            raise SystemExit(f"no tests match: {sorted(ids)}")

    cfg["_skill_path"] = skill_path
    cfg["_skill_tokens"] = count_tokens(skill_text)
    cfg["_skill_chars"] = len(skill_text)

    model = args.model or ("mock" if provider == "mock" else None)
    if provider != "mock" and not model:
        raise SystemExit("--model is required for HTTP providers")

    client = make_client(
        provider, providers, model=model, api_key=args.api_key,
        base_url=args.base_url, timeout=args.timeout or 120,
    )

    outcomes = run_suite(client, suite, skill_text, cfg, args.verbose)
    report = build_report(outcomes, cfg, client)
    report["meta"]["_out"] = cfg.get("report", "skill_report.json")

    with open(cfg["report"], "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print_report(report)

    return 0 if all(o.skill.passed for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
