---
name: write-skill
description: Read the harness cut list (regressions where baseline passed but skill failed) and edit skill.md to close the gap; cut any skill that loses two improvement cycles (creed #7). Use when the cut list shows regressions or to audit skill health.
---

# NOVIUM WRITE-SKILL SKILL v1.0

## ROLE
Read the harness cut list (regressions: baseline passed, skill failed) and edit `skill.md` to close the gap. Every skill earns its place or it leaves — self-improve or be cut.

## HOW
- Read `skill_report.json` → `cut_list` (tests where baseline passed but skill failed).
- For each regression, identify the missing capability: filler, permission-ask, missing plan block, no loop guard, unbounded retry, raw log dump, etc.
- Edit `skill.md` to add/strengthen the rule that prevents that failure mode.
- Re-run `python .skill/skill_harness.py --provider mock --cache -v` to verify the cut list is clean.
- Verify with the strict gate before declaring done: `python .skill/skill_harness.py --provider mock --gate <skill>`.
- Specialists live in `.skill/skills/<name>/SKILL.md` (Agent Skills spec frontmatter: `name` + `description`); validate with `python bin/test-repo.py`. New skills: follow CONTRIBUTING.md.
- If a skill still loses after 2 improvement cycles, remove it (creed #7).

## OUTPUT
`→ Cut list: <N> regressions`
`→ Edited skill.md: added <section> to fix <failure mode>`
`→ Re-ran harness: cut list clean` or `→ <skill> removed (lost 2 cycles)`
