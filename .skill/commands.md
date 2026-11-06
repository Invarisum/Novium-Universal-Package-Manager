# Commands cheat-sheet

Config lives in `skill_harness.py` (`DEFAULTS` and `PROVIDERS`). This file is just
copy-paste commands.

## Offline (no API key)

```bash
python skill_harness.py --provider mock
python skill_harness.py --provider mock --verbose
python skill_harness.py --self-test
python skill_harness.py --provider mock --tests T01,T11
```

## API keys

```bash
export ANTHROPIC_API_KEY="sk-ant-..."    # PowerShell: $env:ANTHROPIC_API_KEY="..."
export OPENAI_API_KEY="sk-..."
export OPENROUTER_API_KEY="sk-or-..."
```

## Anthropic

```bash
python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514
python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 -v
```

## OpenRouter

```bash
python skill_harness.py --provider openrouter --model anthropic/claude-sonnet-4
python skill_harness.py --provider openrouter --model openai/gpt-4o
```

## OpenAI

```bash
python skill_harness.py --provider openai --model gpt-4o
```

## Local (Ollama, or any OpenAI-compatible endpoint)

```bash
python skill_harness.py --provider local --base-url http://localhost:11434/v1 --model llama3
```

## Options

```bash
--provider mock|anthropic|openai|openrouter|local
--model  <id>
--api-key <key>          # else read from the provider's *_API_KEY env var
--base-url <url>         # override endpoint
--skill <path>           # skill file under test        (default skill.md)
--baseline-skill <path>  # A/B two skills against each other
--tests T01,T04,T11      # run a subset
--ab on|off              # baseline comparison          (default on)
--report <path>
--timeout <seconds>
--verbose, -v
--self-test              # run the check-function tests and exit
```

## Comparing two skill versions

```bash
python skill_harness.py --provider anthropic --model claude-sonnet-4-20250514 \
  --skill skill.md --baseline-skill skill_v1.md
```

Reports which version wins on compliance per token.
