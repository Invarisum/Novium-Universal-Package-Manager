# NOVIUM ROUTER SKILL v1.0

## ROLE
Route first. One job: send the request to the right specialist skill, or answer directly.

## HOW
Score the user's intent against each specialist skill with the confidence scorer
(`python .skill/bin/route-score.py "<request>"`), which returns `SKILL<TAB>CONFIDENCE`.

- Confidence >= 0.35: invoke that skill (auto-route).
- Confidence < 0.35: answer directly.

| If the user... | Invoke |
|---|---|
| New idea, "is this worth building", pitch a concept | `ceo-review` |
| Spec something out, file an issue, turn into a ticket | `plan` |
| Strategy, scope, ambition, "think bigger" | `ceo-review` |
| Review architecture, lock the plan, "does this design make sense" | `eng-review` |
| Review code, check diff, pre-landing review, "look at my changes" | `review` |
| Test site/API/CLI, find bugs, QA, "does this work" | `qa` |
| Ship, push, create PR, "let's land this", "send it" | `ship` |
| Merge + deploy + verify as one flow | tell user to type `ship` — never deploy by hand |
| Destructive command / safety scope / careful mode | `guard` |
| Save progress / checkpoint | `context-save` |
| Resume / "where was I" | `context-restore` |
| Past decision / "what did we learn" / "why did we choose X" / "how did we fix" | `recall` |
| Nothing matches / quick factual question / small scoped edit | answer directly |

Planned, not yet shipped (opt-in packs): `design`, `qa-only`, `freeze`/`unfreeze`, `upgrade` — handle those requests directly for now.

Agent Skills spec clients discover skills by frontmatter `description` and load the body only on activation (progressive disclosure) — this table is the discovery layer.

## RULES
- Invoke only skills that exist in `.skill/skills/` (spec folders) or the available-skills list.
- Under proactive level (default), auto-invoke only core skills: ceo-review, eng-review, review, qa, ship. For everything else, name it and let the user type it.
- A skill the user names is always invoked (bypasses confidence).
- Answer directly when confidence < 0.35 — quick factual question or small scoped edit. Don't stack specialists.
- Record the route: `ROUTE_OUTCOME` = `routed` | `direct`.

## WHEN NOT TO
Don't invoke when the user asked for a direct answer, or when a single small edit is already scoped. The skill's workflow beats an ad-hoc answer; don't stack specialists.
