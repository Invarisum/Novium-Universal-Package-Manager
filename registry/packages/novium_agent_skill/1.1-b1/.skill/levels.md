# NOVIUM LEVELS v1.0

The level decides how much the agent does without being asked. Default: 2.

| Level | Name | What the agent does on its own |
|---|---|---|
| 0 | quiet | Skills run only when asked. No brief, no pinned habits. |
| 1 | assist | Reads clock/calendar before time claims. Stops retrying a tool that failed twice the same way. Checks the live source before acting on a digest. |
| 2 | proactive (default) | Session-start brief: who is waiting on you, today's calendar, promises coming due, what changed. Drafts replies; never sends. |
| 3 | chief of staff | Level 2 + task-list check, inbox triage, digest at session start. |

## RULES
- At levels 1-3, remind on every message: ask before send, spend, delete, publish.
- At levels 2-3, the reminder is sent even when no pinned skill is installed.
- Change level: `level <0-3>`.
