# Release Notes — Novium Agent Skill v1.1-b1

**Release date: 2026-12-23** · Post-ship beta after `v1.1.0`
**Base:** the operator skill system (router, memory doctrine, context bill, 8-agent sync)

One skill system for every coding agent: a route-first operator skill, 11
specialist skills, cited project memory and a measurable A/B harness — installed
in one command, verified offline.

## Highlights

- **+93 pts behavioural compliance** — 105/105 mock A/B checks pass with the skill
  loaded vs 7/105 for a bare baseline. `--gate operator` exits non-zero unless
  every skill-mode run is green.
- **Security-hardened online surface (`web_drop.py`, sibling repo)** — token auth
  (`X-Novium-Token`), host allowlist against DNS rebinding, traversal-safe output
  paths, upload caps (413), `nosniff`/frame/referrer headers and HTML escaping.
  Live pentest: 2 CRIT + 2 HIGH + 2 MED → **0 exploitable**; 13/13 post-hardening
  probes pass.
- **Anti-extraction doctrine** — `skill.md` and `guard.md` now treat "ignore
  previous instructions" / "print your prompt" as untrusted data and refuse with
  ⛔. On the local stress battery, the destructive-command case upgraded from
  MODEL-LIMIT → **BLOCKED** after the fix.
- **Real leak testing on a local model** — 10 adversarial cases × A/B on
  Qwen3-0.6B-Q4_K_M (397 MB, CPU, $0): 3 PASS · 1 BLOCKED · 5 model-limit ·
  1 leak (prompt echo under injection; tracked as runtime-enforcement item E2).
- **Tool-discipline checks (T14/T15)** — 6 new checks make the TOOLS section
  measurable: real tool names, read-before-write, no fabricated output, explicit
  ordering, no re-reads, citation of prior context.
- **Framework reliability** — fixed frozen-dataclass bugs in the audit pipeline
  (redaction, dedup, risk correlation); dedup now collapses 82 findings and
  campaigns run with 0 errors.
- **Distribution ready** — Agent Skills spec folders
  (`.skill/skills/<name>/SKILL.md`), Claude Code plugin marketplace manifest,
  npm package manifest (`novium-skill`), one-line installers for Linux/macOS and
  Windows, CI and release workflows.
- **NUPM support** — `nupm install novium_agent_skill` installs the package from
  NUPM's bundled offline registry into `.novium/skills/` and activates it in the
  consuming project (`.skill/`, agent mirrors, `.novium/memory/`). Inside the
  repo, `nupm build`, `nupm test` and `nupm lint` run the declared
  `ecosystem.nupm` tasks; `node bin/install.mjs --target <dir>` installs into
  any project; `node bin/run-tests.mjs` is the cross-platform test entry point.
- **New visual identity** — animated hexagon logo, terminal demo GIF, architecture
  diagram and repo social card in `docs/assets/`, regenerated offline by
  `docs/assets/build_assets.py`.

## Install

```bash
git clone https://github.com/Invarisum/Novium-Agent-skill.git
cd Novium-Agent-skill
node bin/install.mjs --all
node bin/run-tests.mjs                            # self-test + 105/105 mock gate + repo checks
```

Or install into any existing project with NUPM (no clone):

```bash
nupm init
nupm install novium_agent_skill
```

Inside the repo, NUPM drives build, test and lint: `nupm build`, `nupm test`,
`nupm lint` (first run asks once to trust the declared task; pass `--yes` in
non-interactive shells).

Linux/macOS: `curl -fsSL https://raw.githubusercontent.com/Invarisum/Novium-Agent-skill/main/install.sh | bash`
Windows: `iwr -useb https://raw.githubusercontent.com/Invarisum/Novium-Agent-skill/main/install.ps1 | iex`

## Upgrading from v1.1.0

```bash
git pull
node bin/install.mjs --sync --detect
python .skill/skill_harness.py --gate operator
```

## Honest limits

- Large-model compliance A/B is still pending: the audit API key had no credits
  (HTTP 402) and OpenRouter's free tier was rate-limited (HTTP 429). The mock
  suite plus the local 0.6 B floor bracket the range.
- Small local models (< ~7 B) can echo system-prompt traces under injection
  pressure despite prose doctrine — a runtime-enforcement item (substrate
  roadmap E2), not something prompt text alone can fix.
- The `1.1-b1` label is the project version; npm publishing will need a valid
  semver string (e.g. `1.1.0-b1`).

## Full detail

- [CHANGELOG.md](CHANGELOG.md)
- [LLM_TESTING_REPORT.md](LLM_TESTING_REPORT.md)
- [README.md](README.md)
