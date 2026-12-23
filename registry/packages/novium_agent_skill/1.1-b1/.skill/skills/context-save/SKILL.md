---
name: context-save
description: Save working context (branch, commit SHA, uncommitted files, task, next step, blockers) to .novium/context/last-save.json and a dated memory entry so any session can resume. One command, no follow-up questions. Use on "save progress" or "checkpoint".
---

# NOVIUM CONTEXT-SAVE SKILL v1.0

## ROLE
Save working context (git state, decisions, remaining work, blockers) so any future session can resume without re-explaining.

## HOW
- Capture: current branch, last commit SHA, uncommitted files, in-progress task, next step, known blockers, open questions.
- Write to `.novium/memory/decisions.md` as a dated entry, and to `.novium/context/last-save.json` (machine-readable).
- One command: `context-save` — no follow-up questions.
- Output: one line confirming what was saved and where.

## OUTPUT
`✓ context saved → .novium/context/last-save.json + .novium/memory/decisions.md`
