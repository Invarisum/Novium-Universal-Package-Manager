# Filming kit — 3 videos, 1 VM, 1 sitting

**Verified pre-flight: `py scripts/video/smoke.py` → 17/17 PASS.**
Run it once before the camera rolls; if any control regresses it tells you
which beat is not shootable.

Setup (once, before recording):
1. Bare-metal VM snapshot taken (so anything can be rolled back).
2. `pwsh scripts/video/video-install.ps1` — installs the latest repo code
   (editable), registers `nupm` on PATH, prints `nupm 1.4.0`.
3. `pwsh scripts/studio.ps1` in a SECOND tab — the director's console:
   `mode on`, `version 1.4.0`, `ci pause`, `reset`.

Conventions for all videos: black terminal background, big font, voiceover
recorded after (or live), every feature beat is shot twice — take 1, then
`reset` from the studio tab, take 2 identical (state is pristine again).

Determinism cheats (from the studio tab, mid-take if needed):
- `joke <text>` — queue the exact joke that fires next (`joke off` = random)
- `corrupt lock` — tampers `contentHash` (valid JSON) → `nupm lock verify`
  prints `code 1-04: lockfile integrity failed` + the fix route
- `heal lock` — runs `nupm i`, which recomputes the lockfile
- `version 1.4.0` — the version `nupm --version` shows on camera
- `reset` — pristine demo project + empty history + daemon stopped

Note: `nupm restore <lock>` is git-like — on a lockfile that `nupm i`
created in this take it restores to "absent" (deletes it). Use `heal lock`
(`nupm i`) for the on-camera repair; `heal lock` always works.

---

## VIDEO 1 — Official demo (60–75s)

| # | Beat | Command(s) in camera tab | Expected output | Studio tab |
|---|------|--------------------------|-----------------|------------|
| 1 | Version hook | `nupm --version` | `nupm 1.4.0` | `version 1.4.0` before take |
| 2 | Setup plan | `nupm setup --dry-run` | plan w/ fixes per gap | — |
| 3 | Resolve by bare name | `nupm i blender --dry-run` | `Plan resolved… → [winget] blender @ 5.3.1` | — |
| 4 | Real install | `nupm i blender` | downloads, verifies, stores | — |
| 5 | Error-code flex | `nupm lock verify` | `lock: 1 problem(s)` … `code 1-04` + fix route | `corrupt lock` first |
| 6 | Self-heal | `nupm i` then `nupm lock verify` | `lock: OK (…, contentHash verified)` | `heal lock` (optional) |
| 7 | `nupm code` | `nupm code 1-04` | title + inspection + fix route + link | — |
| 8 | History | `nupm log` (tail) | recent changes newest-first | — |
| 9 | Undo | `nupm restore <file>` | `Restored…` | — |
| 10 | Dashboard | `nupm status --json` | full payload | — |
| 11 | Close | `nupm code 0-01` | `completed — nothing to do` | — |

Loop: `reset` → repeat any beat identically (state is pristine again).

---

## VIDEO 2 — Using NUPM wrong on purpose (45–60s)

| # | Beat | Command(s) | Expected | Studio |
|---|------|-----------|----------|--------|
| 1 | 2-02 opener | `nupm install blender` | `not found` + `code 2-02` | — |
| 2 | The fix hint zoom | rerun same | `fix route: nupm search <name>` | — |
| 3 | Search saves you | `nupm search blender` | `BlenderFoundation.Blender` | — |
| 4 | Dry-run lesson | `nupm i blender --dry-run` | `code 0-05` / plan only | — |
| 5 | Troll on | `$env:NOVIUM_TROLL='1'` then typo `nupm instal` | typo joke | `joke <n>` to pick it |
| 6 | Joke rerolls | `nupm joke` | land on `99 little bugs…` | `joke 99 little` |
| 7 | Real history | `nupm joke` | lands on `v1.2-dev3…` | `joke v1.2-dev3` |
| 8 | Lock tamper | `nupm lock verify` | `code 1-04` + fix route | `corrupt lock` |
| 9 | Undo saves the take | `nupm i` → `nupm lock verify` | `lock: OK` | `heal lock` |
| 10 | Close | `nupm restore novium.json` | — | — |

---

## VIDEO 3 — Speedrun (60s, timer overlay)

| # | Segment | Command(s) | Expected | Studio |
|---|---------|-----------|----------|--------|
| 0 | Rules card | — | timer 00:00 | — |
| 1 | Install | `pwsh scripts/video/video-install.ps1` | `nupm 1.4.0 — ready. No terminal restart needed.` | — |
| 2 | Project | `nupm new demo; cd demo; nupm i` | lockfile written | — |
| 3 | Package | `nupm i blender`, `nupm log`, `nupm cache du --top 3` | writes + cache stats | — |
| 4 | Sabotage | `nupm lock verify` | `code 1-04` + fix route | `corrupt lock` |
| 5 | Fix | `nupm i` → `nupm lock verify` | `lock: OK` | `heal lock` |
| 6 | Finish | `nupm status --json` | all green | — |
