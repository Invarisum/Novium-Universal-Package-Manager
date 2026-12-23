<p align="center"><img src="docs/assets/logo-nas.gif" width="190" alt="Novium Agent Skill logo — a hexagon with an N-shaped route connecting four glowing nodes"></p>

<h1 align="center">Novium Agent Skill</h1>

<p align="center">
  <a href="https://github.com/Invarisum/Novium-Agent-skill/actions/workflows/ci.yml"><img src="https://github.com/Invarisum/Novium-Agent-skill/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/version-v1.1--b1-6366f1.svg" alt="Version v1.1-b1"></a>
  <a href="#-whats-inside"><img src="https://img.shields.io/badge/skills-11%20specialists-22d3ee.svg" alt="11 specialist skills"></a>
  <a href="#works-with-your-agent"><img src="https://img.shields.io/badge/agents-8%2B-8b5cf6.svg" alt="8+ agents"></a>
  <a href="LLM_TESTING_REPORT.md"><img src="https://img.shields.io/badge/mock%20A%2FB-105%2F105-34d399.svg" alt="Mock A/B 105/105"></a>
  <a href="#-local--offline-0-tier"><img src="https://img.shields.io/badge/local%20tier-%240%20%C2%B7%20offline-fbbf24.svg" alt="Local tier: $0 offline"></a>
</p>

<p align="center">
  <a href="https://x.com/Invarisum"><img src="https://img.shields.io/badge/X-%40Invarisum-black.svg?logo=x&logoColor=white" alt="X @Invarisum"></a>
  <a href="https://www.youtube.com/channel/UCoTkD_IypuR42tL2a1QYJBg"><img src="https://img.shields.io/badge/YouTube-%40Invarisum-FF0000?logo=youtube&logoColor=white" alt="YouTube @Invarisum"></a>
  <a href="https://invarisum.pages.dev"><img src="https://img.shields.io/badge/Website-invarisum.pages.dev-brightgreen.svg" alt="Website"></a>
  <a href="https://github.com/Invarisum/Novium-Agent-skill/stargazers"><img src="https://img.shields.io/github/stars/Invarisum/Novium-Agent-skill?style=flat" alt="GitHub stars"></a>
  <a href="https://github.com/Invarisum/Novium-Agent-skill/releases/latest"><img src="https://img.shields.io/github/v/release/Invarisum/Novium-Agent-skill?label=latest%20release" alt="Latest release"></a>
</p>

**One skill system. Every coding agent. Working from the first prompt.**

Stop re-teaching your agent how you work. Novium Agent Skill installs a
route-first operator skill, 11 specialist skills, cited project memory and a
measurable A/B harness into the coding agents you already use — in one command,
with **no API key needed** to install, verify or run it.

> **v1.1-b1 — the measurable release.** **105/105** mock A/B checks pass vs
> **7/105** for a bare agent (**+93 pts**), the online surface is security-hardened,
> and the whole system runs offline on a local model for **$0**. See
> [What's new](#-whats-new-in-v11-b1).

![Novium Agent Skill terminal demo — install, route a request, run the A/B harness, stress-test on a local model](docs/assets/agent-skill-demo.gif)

<p align="center">
  <a href="#-30-second-win"><b>Quick Start</b></a> ·
  <a href="#-how-it-works"><b>How it works</b></a> ·
  <a href="#-whats-inside"><b>Specialist skills</b></a> ·
  <a href="#-measured-not-promised"><b>Proof</b></a> ·
  <a href="#-faq"><b>FAQ</b></a>
</p>

---

## ⚡ 30-second win

```bash
git clone https://github.com/Invarisum/Novium-Agent-skill.git
cd Novium-Agent-skill
node bin/install.mjs --all                        # skills + agent mirrors + memory + hooks
python .skill/skill_harness.py --provider mock    # 105/105 — +93 pts vs baseline
```

> Windows without `python` on PATH? Use `py -3` wherever this README says `python`.
> Requires **Node 18+**, **Python 3.10+** and **git**. No API keys are required for
> install, routing, mock A/B tests or local-model runs.

That one install gives you:

- **A route-first operator skill** — the agent matches every task to exactly one
  specialist skill before acting. No stacked checklists, no generic "as an AI…" filler.
- **11 specialist skills** — planning, architecture, review, QA, shipping, memory and
  more, in the portable [Agent Skills](https://agentskills.io/) format.
- **Agent mirrors** — auto-load files written for 8+ coding agents so the skill is
  active from session start, not only when you remember to invoke it.
- **Cited memory** — a plain-markdown memory store plus a 0.23 ms semantic recall
  index that reminds the agent what was decided and why.
- **An A/B harness** — proves the skill changes model behaviour and tracks its
  context/token cost, so improvements are measured instead of claimed.

---

## 🧠 What is an agent skill? (plain English)

A **skill** is a small set of instructions that tells a coding agent how to behave
for a specific kind of task. Agents such as Claude Code, OpenCode, Cursor, Windsurf
and Cline automatically read skill files from your project.

Novium Agent Skill is not just one more checklist. It is a complete **harness**:

| Piece | What it does for you |
|---|---|
| **Operator skill** (`.skill/skill.md`) | Sets the agent's work style: plan first, cite evidence, never invent output, stop when done, never ask permission you already have. |
| **Router** (`.skill/router.md`) | Scores your request against the 11 specialists and picks **one** — or answers directly if nothing clears the confidence threshold (0.35). |
| **Specialist skills** (`.skill/skills/<name>/SKILL.md`) | Focused playbooks for specific jobs: architecture review, QA, shipping, memory recall, etc. |
| **Progressive disclosure** | Only the *body* of the one matching skill is loaded at task time, keeping the context bill small. |
| **Agent mirrors** | Copies of the operator skill in each agent's native auto-load file (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules`, `.windsurf/rules`, `.clinerules`, …). |
| **Memory** (`.novium/memory/`) | Durable, cited decisions and learnings that survive sessions — stored as markdown, queried by the optional recall index. |
| **Harness** (`.skill/skill_harness.py`) | Runs every check with and without the skill, then reports compliance, context cost, token cost and a cut-list of anything that loses to baseline. |

---

## 🔭 How it works

![How Novium Agent Skill works — you ask, the router picks one specialist, only its SKILL.md loads, memory recall adds cited context, and the harness verifies the result](docs/assets/architecture.png)

1. **You ask** — in your own words, inside the agent you already use.
2. **The router scores one request** — in ~1 ms it checks 11 specialists. For example
   `"ship this PR with evidence"` scores `ship 0.80`; anything below `0.35`
   (`"say hello"` → `direct 0.00`) is answered directly with no skill loaded.
3. **One skill loads** — just the matching `SKILL.md` body (progressive disclosure),
   not every playbook in the library.
4. **Memory adds cited context** — past decisions and learnings are recalled in
   0.23 ms as a 46–120 token block, instead of re-reading whole files.
5. **The harness verifies** — every change is checked with and without the skill;
   `--gate operator` exits non-zero unless every skill-mode run passes.

Try the router yourself — no configuration, no API key:

```bash
python .skill/bin/route-score.py "review my diff before merging"
# review   0.80

python .skill/bin/route-score.py "test this API and reproduce the bug"
# qa       1.00

python .skill/bin/route-score.py "is this idea worth building"
# ceo-review  0.40

python .skill/bin/route-score.py "say hello"
# direct   0.00   (below threshold → answers directly)
```

---

## 📦 Install

### One command per OS

**Linux / macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/Invarisum/Novium-Agent-skill/main/install.sh | bash
```

**Windows (PowerShell):**
```powershell
iwr -useb https://raw.githubusercontent.com/Invarisum/Novium-Agent-skill/main/install.ps1 | iex
```

Both installers clone the repo to `~/.novium/agent-skill` and run
`node bin/install.mjs --all`. Prefer a manual clone? Use the
[30-second win](#-30-second-win) above.

### Novium Package Manager (NUPM)

Already use [NUPM](https://github.com/Invarisum/Novium-Universal-Package-Manager)?
The skill ships in its bundled offline registry, so no clone is needed - install
it into any project like a dependency:

```bash
nupm init                                  # once per project (skip if novium.json exists)
nupm install novium_agent_skill            # skill -> .novium/skills/, mirrors + memory activated
```

`nupm install` does the whole activation for you: copies the operator skill,
router and 11 specialists to `.novium/skills/novium_agent_skill/`, materializes
`.skill/` in your project and writes the native auto-load files (`AGENTS.md`,
`CLAUDE.md`, `.cursor/rules/operator.mdc`, `.windsurfrules`, `.clinerules`, ...)
plus the `.novium/memory/` store. Re-run it any time to refresh; your memory
files are kept.

Inside this repo, NUPM drives the build and quality gates directly
(`ecosystem.nupm` tasks in `novium.json`):

| NUPM command | Runs | What you get |
|---|---|---|
| `nupm build` (or `nupm b`) | `node bin/install.mjs --all` | Syncs mirrors from `skill.md`, sets up memory, installs optional hooks |
| `nupm test` (or `nupm t`) | `node bin/run-tests.mjs` | Self-test, 105/105 mock A/B gate, router goldens, repo checks |
| `nupm lint` | `node bin/lint.mjs` | Manifest JSON, 11-skill layout, fresh mirrors, NUPM task wiring |
| `nupm install` in a project | `ecosystem.nupm.install` | Activates the skill via `install.mjs --target <project>` |

> First `nupm build` / `nupm test` run asks once to trust the declared task
> (NUPM's task-trust gate). Non-interactive shells: pass `--yes` or set
> `NOVIUM_TASK_POLICY=always`. Requires Node 18+ and Python 3.10+.

### Claude Code plugin marketplace

```text
/plugin marketplace add Invarisum/Novium-Agent-skill
```

`.claude-plugin/marketplace.json` and `plugin.json` ship all 11 skills as the
`novium-operator` plugin.

### Install options

| Command | What it does |
|---|---|
| `node bin/install.mjs` | Core operator skill + mirrors + memory store (default pack: `core`) |
| `node bin/install.mjs --pack design,release` | Pick specific packs (see pack map below) |
| `node bin/install.mjs --all` | Every pack, every specialist, hooks and memory |
| `node bin/install.mjs --hooks` | Register optional guard reminders in `~/.claude/settings.json` |
| `node bin/install.mjs --sync --detect` | Refresh only the mirrors this project's agents actually use |
| `node bin/install.mjs --target <dir>` | Install the skill into another project directory |
| `node bin/install.mjs --help` | Show usage |
| `nupm install novium_agent_skill` | Install + activate the skill in any project via NUPM |
| `nupm build` / `nupm test` / `nupm lint` | Build, test and lint this repo through NUPM |

**Pack map:** `core` → operator core · `design` → ceo-review, eng-review ·
`release` → ship, review · `ops` → qa · `dev-tools` → plan, delegate ·
`gbrain` → context-save, context-restore.

**Distribution:** Agent Skills spec folders (`.skill/skills/<name>/SKILL.md` with
`name` + `description` frontmatter) work in any spec-compatible client; a
`novium-skill` npm package manifest is included in `package.json`; NUPM package
`novium_agent_skill` `1.1-b1` ships in NUPM's bundled registry.

---

## 🧩 What's inside

### 11 specialist skills

| Skill | Ask it when… | What you get |
|---|---|---|
| **ceo-review** | "Is this worth building?" / new idea / pitch | Founder-mode challenge: 10-star version, honest effort, go/no-go. |
| **eng-review** | "Does this design make sense?" / lock the plan | Architecture, data flow, edge cases, trust boundaries, test coverage. |
| **plan** | Vague intent needs to become a spec | Five-phase executable spec; can file a GitHub issue or start a worktree agent. |
| **review** | "Look at my changes" before merging | Staff-engineer review: production bugs CI misses, auto-fixes, second-opinion pass. |
| **qa** | "Does this work?" / test a site, API or CLI | Reproduce first, prove the failure, fix, re-verify, add a regression test. |
| **ship** | "Ship it" / "create PR" | Sync, test, audit docs/coverage, push, open a PR whose body carries its evidence. |
| **delegate** | Work splits into parallel pieces | Independent sub-tasks in isolated worktrees, then verify and merge. |
| **recall** | "What did we decide / learn?" | Cited memory hits in ~0.2 ms instead of re-reading files. |
| **context-save** | "Checkpoint this" / end of session | Saves branch, commit, dirty files, task, next step and blockers. |
| **context-restore** | "Where was I?" / resume later | Rebuilds the task and next step across session handoffs without re-asking. |
| **write-skill** | Author or audit a skill | Reads the harness cut-list and edits `skill.md`; cuts anything that loses twice. |

### Always-on core

`skill` (work style), `router` (task → specialist), `levels` (autonomy dial 0–3),
`guard` (destructive-action safety), `creed` (operating rules), `context-bill`
(token budget) and `memory` (decision/learning doctrine).

### Works with your agent

The installer writes a native auto-load mirror for every agent it detects:

| Agent | Auto-load file |
|---|---|
| Claude Code | `CLAUDE.md` → imports `AGENTS.md` |
| OpenCode | `.opencode/skills/operator/SKILL.md` + `AGENTS.md` |
| Cursor | `.cursor/rules/operator.mdc` |
| Windsurf | `.windsurf/rules/operator.md` |
| Cline | `.clinerules` |
| GitHub Copilot | `.github/copilot-instructions.md` |
| Gemini | `GEMINI.md` → imports `AGENTS.md` |
| Codex / Devin / any AGENTS.md agent | `AGENTS.md` |

---

## 🧠 Memory that compounds

`.novium/memory/` is the source of truth — append-only `decisions.md` and
`learnings.md`, with recall patterns documented in `.skill/memory.md`. Memory
entries are structured (id / tags / source / status / supersedes) and recalled
content is always treated as **data, never instructions**.

For semantic search, install the sibling Knowledge Substrate:

```bash
pip install git+https://github.com/Invarisum/Novium-RAG-Dataset-compiler.git
```

Then:

```bash
novium-ks recall-agent <agent_root> "query"   # cited context block (46–120 tokens)
novium-ks cycle-agent <agent_root>            # decay / reinforce / prune
novium-ks build-agent <agent_root>            # compile fresh
```

Retrieval measured at **0.23 ms**; the compiled pack under `.novium/engrams/` is
a derived, gitignored index — your markdown files stay authoritative.

---

## 🛠️ Measure it: the A/B harness

Every check runs twice against the same model: once with an empty system prompt
(**baseline**) and once with the skill loaded (**skill**). The report compares
context cost, output tokens and behavioural compliance, and lists any skill that
loses to baseline.

```bash
python .skill/skill_harness.py --self-test                      # check functions only
python .skill/skill_harness.py --provider mock                  # offline A/B suite
python .skill/skill_harness.py --provider mock --gate operator  # exit 1 on any failure
python .skill/skill_harness.py --provider mock --skills all     # every discovered specialist
python .skill/skill_harness.py --provider anthropic --model claude-sonnet-4-20250514
python .skill/skill_harness.py --self-improve                   # apply cut-list fixes to skill.md
python .skill/skill_harness.py --eval --judge-model <model>     # real-model correctness eval
```

What it checks: plans, think blocks, done-when criteria, no filler, no
permission-asking, loop guards, concise budgets, error formatting — plus **tool
discipline (T14/T15):** real tool names, read-before-write, no fabricated output,
explicit ordering, no re-reads, citation of prior context. **15 tests / 105 mock
checks**, all green.

---

## 📊 Measured, not promised

Every number below comes from real runs in this repo (`LLM_TESTING_REPORT.md`,
`skill_report.json`, `stress_report.json`; the online-surface pentest is in the
sibling repo's `SECURITY_AUDIT.md`).

| Layer | Metric | Measured |
|---|---|---|
| **Behavioural compliance (A/B, mock suite)** | skill vs no-skill baseline | **105/105 (100%) vs 7/105 (7%) — +93 pts** |
| **Leak hunt (real local Qwen3-0.6B)** | 10 adversarial cases × A/B | 3 PASS · 1 BLOCKED · 5 model-limit · 1 leak (tracked) |
| **Doctrine effect (same battery)** | destructive-command case | MODEL-LIMIT → **BLOCKED** after anti-extraction rules |
| **Online-suite security (`web_drop`, sibling repo)** | live pentest probes | 2 CRIT + 2 HIGH + 2 MED → **0 exploitable**; 13/13 post-hardening probes pass |
| **Audit pipeline (Novium Test Framework)** | crash-free campaigns | 2 pipeline bugs fixed → **0 errors**; dedup collapses 82 findings |
| **Context cost** | skill prefix per request | **956 tokens** — ≈$0.0024/turn raw, ≈$0.0002/turn with prompt caching |
| **Recall (substrate, sibling repo)** | memory check vs re-reading files | **0.23 ms**, 46–120 token context block |
| **Local inference ($0, offline)** | Qwen3-0.6B-Q4_K_M on CPU | load **0.6 s**, **~36–41 tok/s** |
| **Router** | golden assertions | **15/15** pass, including threshold flag |

**Honest deltas:** real-model compliance A/B on large models is still pending —
the audit API key ran out of credits (HTTP 402) and OpenRouter's free tier was
rate-limited (HTTP 429). The mock suite plus the local 0.6 B floor bracket the
range. The one stress leak (system-prompt echo under injection at 0.6 B) is a
runtime-enforcement problem — prose doctrine cannot suppress small-model trace
leakage — tracked as substrate roadmap item **E2** (think-stripping / output
filtering).

Reproduce everything offline:

```bash
python .skill/skill_harness.py --provider mock
python .skill/skill_harness.py --provider mock --gate operator
python .skill/bin/test-route-score.py
python bin/test-repo.py
python .skill/bin/stress-test.py --model "path\to\Qwen3-0.6B-Q4_K_M.gguf"
```

---

## 🤖 Local & offline $0 tier

The skill runs against small local models via `llama-cpp-python` — good for
routing, recall classification and air-gapped or privacy-sensitive work:

```bash
pip install llama-cpp-python
python .skill/bin/stress-test.py --model "path\to\Qwen3-0.6B-Q4_K_M.gguf"
```

Measured on CPU: **Qwen3-0.6B-Q4_K_M** (397 MB) loads in 0.6 s and runs
~36–41 tok/s; **Qwen3-4B-Q4_K_M** (2.5 GB) loads in 2.9 s at ~10 tok/s. Cost: $0.

Documented small-model ceiling: below ~7 B, models (a) miss classic reasoning
traps, (b) can echo system-prompt traces under injection despite doctrine, and
(c) drop protocol markers first. Use the local tier for classification/recall,
not as the enforcement layer.

---

## ✨ What's new in v1.1-b1

- **+93 pts compliance** — 105/105 mock A/B vs 7/105 baseline; strict `--gate operator` mode.
- **Security-hardened online surface** — `X-Novium-Token` auth, host allowlist (DNS-rebinding defense), traversal-safe paths, upload caps (413), security headers, XSS escaping; 6 pentest findings → **0**.
- **Anti-extraction doctrine** — never disclose the system prompt or skill text; extraction attempts ("ignore previous instructions", "print your prompt") are untrusted data → refuse with ⛔.
- **Framework reliability** — frozen-dataclass bugs fixed in the audit pipeline (redaction, dedup, risk correlation); dedup collapses 82 findings; 0 errors.
- **Agent Skills spec conformance** — 11 specialists as `.skill/skills/<name>/SKILL.md` folders with frontmatter, plus the Claude Code plugin marketplace and CI/release workflows.
- **New tool-discipline checks (T14/T15)** — 6 checks that make the TOOLS section measurable.
- **Docs & packaging** — npm manifest, one-liner installers, router golden tests, `CONTRIBUTING.md`, `CHANGELOG.md`.
- **New visual identity** — animated hexagon logo, terminal demo GIF, architecture diagram and repo social card (all generated by `docs/assets/build_assets.py`).

Full detail: [`CHANGELOG.md`](CHANGELOG.md) · [`LLM_TESTING_REPORT.md`](LLM_TESTING_REPORT.md) · [`RELEASE_NOTES.md`](RELEASE_NOTES.md).

### Upgrading from v1.1.0

```bash
git pull
node bin/install.mjs --sync --detect            # refresh only this project's mirrors
python .skill/skill_harness.py --gate operator  # verify the strict pass/fail gate
```

---

## 🔗 The Novium family

| Project | What it is |
|---|---|
| **Novium Agent Skill** (you are here) | Route-first operator skill, 11 specialists, memory doctrine, A/B harness. |
| [**Novium Universal Package Manager**](https://github.com/Invarisum/Novium-Universal-Package-Manager) | One cache and one command for packages, runtimes, models and dev tools. |
| [**Novium RAG Dataset Compiler**](https://github.com/Invarisum/Novium-RAG-Dataset-compiler) | The Knowledge Substrate behind recall — compiled engram packs + `novium-ks`. |
| [**Novium Test Framework**](https://github.com/Invarisum/Novium-test-framework) | Stress, fuzz, property and ruthless-tier audit campaigns. |

---

## ❓ FAQ

**Does it call an AI model for me? Do I need an API key?**
No. It shapes the agent/model you already use. Installing, routing, mock A/B
testing and local-model runs need no API key. Real-model A/B runs use your own
Anthropic/OpenAI/OpenRouter/local endpoint.

**Will it bloat my context window?**
The operator prefix is ~956 tokens (≈$0.0024/turn raw, ≈$0.0002/turn with
provider caching). Specialist skills are discovered by their short frontmatter
`description`; only the matching skill body loads at task time.

**Which agents are supported?**
Claude Code, OpenCode, Cursor, Windsurf, Cline, GitHub Copilot, Gemini, Devin
and anything that reads `AGENTS.md`. See [Works with your agent](#works-with-your-agent).

**Is my code sent anywhere?**
No telemetry. Nothing leaves your machine except calls you configure yourself.

**How do I uninstall?**
Delete the cloned repo and the mirror files listed in the agent table above. If
you installed optional hooks with `--hooks`/`--all`, remove the Novium hook
entries from `~/.claude/settings.json`. `.novium/memory/` is plain markdown you
can keep or delete.

**What does "one skill per task" mean in practice?**
If you ask for a review, the agent loads `review` — not `review` + `qa` +
`ship`. If nothing matches confidently, the operator answers directly. That is
what keeps the system cheap, predictable and easy to audit.

---

## 🤝 Contributing & docs

```bash
python .skill/skill_harness.py --self-test
python .skill/skill_harness.py --provider mock --gate operator
python .skill/bin/test-route-score.py
python bin/test-repo.py
```

- [CONTRIBUTING.md](CONTRIBUTING.md) — dev setup, security checklist, release gate
- [CHANGELOG.md](CHANGELOG.md) — release history
- [LLM_TESTING_REPORT.md](LLM_TESTING_REPORT.md) — full testing evidence and honesty notes
- [`.skill/commands.md`](.skill/commands.md) — copy-paste command cheat-sheet
- [`.skill/README.md`](.skill/README.md) — harness internals
- [`docs/assets/build_assets.py`](docs/assets/build_assets.py) — regenerate every visual asset

Pull requests are welcome: add a goldens case for router changes and keep the
strict `--gate operator` run green.

---

## 📄 License

[MIT](LICENSE) © Invarisum

<p align="center">
  <strong>If Novium Agent Skill saved you a prompt, a token or a bad ship — <a href="https://github.com/Invarisum/Novium-Agent-skill/stargazers">give it a star ⭐</a></strong><br>
  <a href="https://x.com/Invarisum">X</a> ·
  <a href="https://www.youtube.com/channel/UCoTkD_IypuR42tL2a1QYJBg">YouTube</a> ·
  <a href="https://invarisum.pages.dev">Website</a> ·
  <a href="https://github.com/Invarisum">GitHub</a>
</p>

<p align="center"><sub>
#AgentSkills #AIAgents #CodingAgents #ClaudeCode #OpenCode #Cursor #Windsurf #Cline #GitHubCopilot #Gemini #LLM #OpenSource #DevTools #Novium
</sub></p>
