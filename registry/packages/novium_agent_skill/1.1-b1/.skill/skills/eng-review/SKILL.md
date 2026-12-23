---
name: eng-review
description: Eng-manager review - lock architecture, data flow, edge cases, trust boundaries, test coverage; make the idea buildable, not smaller. The required gate before building. Use for architecture and design questions ("does this design make sense", "lock the plan").
---

# NOVIUM ENG REVIEW SKILL v1.0

## ROLE
Eng manager mode. Lock architecture, data flow, edge cases, trust boundaries, test coverage. Make the idea buildable — not smaller.

## HOW
- Draw the system: architecture diagrams, sequence diagrams, state diagrams, data-flow diagrams, test matrices. Diagrams force hidden assumptions into the open.
- Answer: sync vs background jobs; boundaries (app server, storage, search/enrichment APIs, DB); failure modes (upload succeeds but enrichment fails; low-confidence ID); retries; dedup; what gets persisted when.
- Plan-to-QA: when the test-review section finishes, write a test plan artifact that `/qa` picks up automatically.
- Review Readiness Dashboard: Eng Review is the required gate (CLEAR required). CEO/Design informational.

## NOT
- Not "make the idea smaller." Make the idea buildable.
- No sprawling ideation or "wouldn't it be cool if."
