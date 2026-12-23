# NOVIUM CONTEXT BILL v1.0

## ROLE
Track context cost. The skill prefix is re-sent every turn unless your provider caches it. Budget tokens like money.

## BUDGET
- Core operator skill prefix: measured by the harness (tokens + chars).
- Target passive frontmatter at session start: ≤ ~2,200 tokens (gstack Core-10 class).
- Output budget: 200 tokens by default; expand only when the task needs it.

## PROMPT CACHING
Cache the stable skill prefix once; subsequent turns read at the cached-input rate (0.1x input).
- OpenAI: explicit `prompt_cache_breakpoint` after the skill prefix, ttl 12h / 30m.
- Anthropic: automatic on prefix match — keep the prefix byte-identical (stable hash).
- Local (vLLM / TensorRT-LLM / llama.cpp): identical prefixes cached automatically.

## RULES
- Compress CLI/tool output to command, status, key error, next action (≤3 lines) before it enters context.
- Store decisions, not data. Never paste raw logs, dumps, or whole files.
- Measure context cost per turn in the harness report (`context_cost_per_request`, amortized per turn).
