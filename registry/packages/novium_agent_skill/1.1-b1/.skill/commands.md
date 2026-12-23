# Commands cheat-sheet

Config lives in `skill_harness.py` (`DEFAULTS` and `PROVIDERS`). This file is just
copy-paste commands. Run from the repo root.

## Offline (no API key)

```bash
python .skill/skill_harness.py --provider mock
python .skill/skill_harness.py --provider mock --verbose
python .skill/skill_harness.py --self-test
python .skill/skill_harness.py --provider mock --tests T01,T11
python .skill/skill_harness.py --provider mock --gate operator   # strict pass/fail
```

## Agent auto-load mirrors

```bash
python .skill/skill_harness.py --sync          # rewrite every agent mirror from skill.md
python .skill/skill_harness.py --sync --detect # sync only the mirrors this project's agents use
```

## API keys

```bash
export ANTHROPIC_API_KEY="sk-ant-..."    # PowerShell: $env:ANTHROPIC_API_KEY="..."
export OPENAI_API_KEY="sk-..."
export OPENROUTER_API_KEY="sk-or-..."
```

## Anthropic

```bash
python .skill/skill_harness.py --provider anthropic --model claude-sonnet-4-20250514
python .skill/skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 -v
```

## OpenRouter

```bash
python .skill/skill_harness.py --provider openrouter --model anthropic/claude-haiku-5.5
python .skill/skill_harness.py --provider openrouter --model openai/gpt-4o-mini
```

## OpenAI

```bash
python .skill/skill_harness.py --provider openai --model gpt-4o
```

## Local (Ollama, or any OpenAI-compatible endpoint)

```bash
python .skill/skill_harness.py --provider local --base-url http://localhost:11434/v1 --model llama3
```

## Options

```bash
--provider mock|anthropic|openai|openrouter|local
--model  <id>
--api-key <key>          # else read from the provider's *_API_KEY env var
--base-url <url>         # override endpoint
--skill-path <path>      # skill file under test        (default .skill/skill.md)
--baseline-prompt <text> # custom baseline prompt       (default empty)
--skills <list|all>      # comma list, or 'all' (discovered from .skill/skills/);
                         # default: operator + 6 tested specialists
--gate <skill|all>       # strict mode: exit 1 unless every skill-mode run passes
--tests T01,T04,T11      # run a subset
--report <path>          # report output                (default skill_report.json)
--self-test              # run the check-function tests and exit
--sync                   # rewrite the agent auto-load mirrors, then exit
--detect                 # scan project for agent families; sync only theirs (use with --sync)
--cache                  # enable prompt-cache-aware reporting
--prompt-cache-ttl <ttl> # cache ttl                    (default 30m)
--context-bill           # include the context bill in the report
--context-budget <n>     # context budget in tokens     (default 3000)
--eval                   # real-model correctness eval (judge required)
--judge-model <id>       # judge model for --eval
--self-improve           # apply cut-list fixes to the skill file
--parallel               # run test pairs concurrently
--max-workers <n>        # parallel workers             (default 4)
--verbose, -v
```

## Comparing against a custom baseline

```bash
python .skill/skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 \
  --skill-path .skill/skill.md --baseline-prompt "You are a helpful assistant."
```

Reports which side wins on compliance per token. A/B is always on (skill vs baseline);
pass `--baseline-prompt` to change the baseline prompt.