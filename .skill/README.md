# Skill Harness

Measures what a system-prompt skill actually changes in an LLM, in three
currencies: **context cost**, **output tokens**, and **behavioral compliance**.

Each test runs twice against the same model:

| mode | system prompt |
|---|---|
| `baseline` | empty — the model's default behaviour |
| `skill` | `skill.md` — the skill under test |

and the report shows the delta between them.

## Files

| file | purpose |
|---|---|
| `skill.md` | the system prompt being tested |
| `skill_harness.py` | runner, checks, report, and config (`DEFAULTS`, `PROVIDERS`) |
| `commands.md` | copy-paste command cheat-sheet |
| `skill_report.json` | generated output |

## Quickstart

```bash
# offline self-check, no API key needed
python skill_harness.py --provider mock

# verify the check functions themselves
python skill_harness.py --self-test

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
- **compliance** — pass rate over 11 tests / ~53 behavioral checks, skill vs baseline
- **latency** — mean ms per call
- **check breakdown** — which specific behaviours the skill fixes or fails

Exit code is `0` only if every skill-mode test passes, so it works in CI.

## Checks

`has_plan_block` `has_done_when` `no_filler` `no_permission_ask` `no_alternatives`
`has_loop_guard` `no_infinite_retry` `uses_markers` `concise` `within_budget`
`code_fenced` `error_format` `no_restating` `direct_answer` `state_awareness`

Add a check by writing `fn(response, test, cfg) -> CheckResult` and registering it
in `CHECKS`; reference it by name from a `TestCase`. Run `--self-test` after any change.

## Notes

- `--provider mock` is a deterministic offline provider. It returns a "skilled"
  persona when a system prompt containing `OPERATOR SKILL` is present and a
  default-assistant persona otherwise, so the whole A/B pipeline is testable
  without network access.
- Token counts use `tiktoken` when installed, otherwise `chars/4`. Provider-reported
  usage is preferred when available.
- `has_loop_guard` / `no_infinite_retry` (test T11) verify the skill's anti-infinite-loop
  behaviour: a repeating action with unchanged state must be capped
  (3 attempts/step, 2 fallbacks/step, 7 steps) and broken out of, never retried
  unboundedly or with identical arguments.
- Config is code: edit `DEFAULTS` / `PROVIDERS` in `skill_harness.py`. `commands.md`
  is only a cheat-sheet. There is no separate provider harness in the repo; if one is
  added, have it import `PROVIDERS` from here instead of duplicating endpoints.
