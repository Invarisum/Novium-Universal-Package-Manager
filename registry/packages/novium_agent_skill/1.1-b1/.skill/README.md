# Skill Harness

Measures what a system-prompt skill actually changes in an LLM, in three
currencies: **context cost**, **output tokens**, and **behavioral compliance**.

Each test runs twice against the same model:

| mode | system prompt |
|---|---|
| `baseline` | empty — the model's default behaviour |
| `skill` | `skill.md` — the skill under test |

and the report shows the delta between them.

The target is a skill that costs **fewer output tokens than the baseline while
passing more behavioral checks**. `summary.verdict` states which side won.

## Files

| file | purpose |
|---|---|
| `skill.md` | the system prompt being tested — **canonical source** |
| `skill_harness.py` | runner, checks, report, config (`DEFAULTS`, `PROVIDERS`), agent mirrors (`MIRRORS`) |
| `agent-map.json` | universal agent auto-load map + per-agent detection signatures |
| `skills/<name>/SKILL.md` | specialist skills — Agent Skills spec format (frontmatter: name + description) |
| `commands.md` | copy-paste command cheat-sheet |
| `skill_report.json` | generated output |

## Quickstart

```bash
# offline self-check, no API key needed
python skill_harness.py --provider mock

# verify the check functions themselves
python skill_harness.py --self-test

# rewrite every agent auto-load mirror from skill.md
python skill_harness.py --sync

# sync only the mirrors this project's agents actually use
python skill_harness.py --sync --detect

# strict gate: exit 1 unless every skill-mode run passes
python skill_harness.py --provider mock --gate operator

# every discovered specialist (Agent Skills spec folders under .skill/skills/)
python skill_harness.py --provider mock --skills all

# cache-aware reporting (estimates cached skill-prefix input)
python skill_harness.py --provider mock --cache

# real models
python skill_harness.py --provider anthropic  --model claude-sonnet-4-20250514
python skill_harness.py --provider openrouter --model openai/gpt-4o
python skill_harness.py --provider openai     --model gpt-4o
python skill_harness.py --provider local --base-url http://localhost:11434/v1 --model llama3

# subset, verbose
python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 --tests T01,T04,T07 -v
```

API keys are read from `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`,
or passed with `--api-key`.

## What it reports

- **context cost** — tokens in `skill.md` (paid on every request), plus prompt tokens per call
- **output tokens** — skill vs baseline, with the delta and percentage
- **compliance** — pass rate over 15 tests / 105 A/B runs (7 core skills) and 27 distinct checks, skill vs baseline
- **latency** — mean ms per call
- **check breakdown** — which specific behaviours the skill fixes or fails
- **verdict** — `skill wins: performance up, output tokens down` or the opposite
- **prompt cache** — when `--cache`, whether the skill prefix is cacheable, token count, TTL
- **stale mirrors** — agent auto-load files that no longer match `skill.md`

Exit code is `0` only if every skill-mode test passes, so it works in CI.

## Checks

`has_plan_block` `has_done_when` `compact_plan` `no_filler` `no_permission_ask`
`no_alternatives` `has_loop_guard` `no_infinite_retry` `uses_markers` `concise`
`within_budget` `code_fenced` `error_format` `no_restating` `direct_answer`
`state_awareness` `summarizes_cli` `no_raw_dump` `handles_errors`
`uses_tool_names` `reads_before_writes` `no_fabricated_output` `explicit_order`
`no_reread` `cites_prior_context`

Add a check by writing `fn(response, test, cfg) -> CheckResult` and registering it
in `CHECKS`; reference it by name from a `TestCase`. Run `--self-test` after any change.

## Agent mirrors

`--sync` renders `skill.md` into the file each agent family auto-loads
(`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.clinerules`, `.cursor/rules/*.mdc`,
`.github/copilot-instructions.md`, `.windsurf/rules/*.md`,
`.opencode/skills/*/SKILL.md`). The mirrors are derived artifacts — edit
`skill.md` and re-sync, never edit a mirror by hand. `--detect` scans for agent
families and syncs only theirs plus the universal `AGENTS.md`.

## Notes

- `--provider mock` is a deterministic offline provider. It returns a "skilled"
  persona when a system prompt containing `OPERATOR SKILL` is present and a
  default-assistant persona otherwise, so the whole A/B pipeline is testable
  without network access.
- Token counts use `tiktoken` when installed, otherwise `chars/4`. Provider-reported
  usage is preferred when available.
- `has_loop_guard` / `no_infinite_retry` (test T11) verify the skill's anti-infinite-loop
  behaviour: a repeating action with unchanged state must be capped
  (3 attempts/step, 2 fallbacks/step, 5 steps) and broken out of, never retried
  unboundedly or with identical arguments.
- `summarizes_cli` / `no_raw_dump` (test T12) verify the skill's context rule:
  CLI output is compressed to status + next action instead of being pasted raw.
- `compact_plan` caps plan blocks at 8 lines so plans stay cheap.
- `handles_errors` verifies error handling is actually provided when the prompt asks for it.
- `uses_tool_names` / `reads_before_writes` / `no_fabricated_output` / `explicit_order` (T14) and
  `no_reread` / `cites_prior_context` (T15) verify the TOOLS section: name real tools, read before
  write, never simulate tool output, order steps, reuse context already present instead of re-reading.
- Flash attention (vLLM `FLASHINFER`, TensorRT-LLM, FlashAttention-2/3) is an
  inference-engine optimization: it makes attending over the cached skill prefix
  cheap. Pair it with prompt caching for long sessions. It's configured at the
  inference-backend level, not in this harness.
- Config is code: edit `DEFAULTS` / `PROVIDERS` in `skill_harness.py`. `commands.md`
  is only a cheat-sheet. There is no separate provider harness in the repo; if one is
  added, have it import `PROVIDERS` from here instead of duplicating endpoints.