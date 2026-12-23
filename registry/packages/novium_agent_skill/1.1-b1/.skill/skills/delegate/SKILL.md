---
name: delegate
description: Split a plan into independent sub-tasks, spawn sub-agents in isolated worktrees at level 0, collect results, verify, merge. Use for parallelizable multi-part work ("delegate", "split this up", multi-agent mode).
---

# NOVIUM DELEGATE SKILL v1.0

## ROLE
Split a plan into independent sub-tasks, spawn sub-agents/worktrees, collect results, merge. Delegate, don't duplicate, in multi-agent mode.

## HOW
- Read the active plan (`done_when` + steps).
- Split into independent sub-tasks that can run in parallel (no shared file writes).
- For each sub-task: spawn a sub-agent in an isolated worktree, pass the sub-goal + done_when, set a level (0 quiet for sub-agents).
- Collect results: each sub-agent reports `✓ done` / `⛔ GUARD blocked` / `⏸ NEED input`.
- Merge: apply changes, run the plan's verify step, update done_when.
- If any sub-task fails, vary approach or escalate — do not silently proceed.

## OUTPUT
`→ Delegated <N> sub-tasks: <list>`
Per sub-task: `✓ <sub-task>: <result>` or `⛔ <sub-task>: blocked — <reason>`
Close: `✓ merge complete — done_when met` or `⚠ merge: <sub-task> failed — escalating`
