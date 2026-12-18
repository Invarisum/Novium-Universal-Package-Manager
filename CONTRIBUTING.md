# Contributing to NUPM

Thanks for helping improve the Novium Universal Package Manager.

## Getting started

```powershell
python -m pip install -e ".[dev,signing,audit]"   # ruff, mypy, coverage, hypothesis, pre-commit, cryptography, pyyaml
python -m pytest tests -q                  # 2,200+ tests
pre-commit install                          # wire the same gates into git
```

Python **3.10+** is required (see `pyproject.toml`). `pixi` users can instead run
`pixi run ci` (lint + type + coverage) once the environment is installed.

## Before you open a PR

Run the same gates CI runs (`.github/workflows/ci.yml`):

```powershell
python -m ruff check .                      # lint
python -m mypy                              # static types (nupm package)
python -m coverage run -m pytest tests
python -m coverage report
python novium-upm.py lock verify            # lockfile integrity
python novium-upm.py h --path . --no-workspace   # hardening gate
docker compose config --quiet               # IaC validity (when docker is present)
pre-commit run --all-files                  # the same gates as commit/push hooks
```

All of these must pass. Keep changes focused and add/extend tests under
`tests/` (one `unittest.TestCase`, discovered automatically).

## Code conventions

- No comments unless they add real value; prefer clear names.
- Follow the existing module boundaries:
  - `nupm/cli.py` — argparse front-end + re-exports (`main`, `execute_install`).
  - `nupm/commands.py` — one `cmd_*` handler per subcommand.
  - `nupm/install.py` — the resolve → select-artifact → fetch → install engine.
  - domain logic lives in its own module (`solver`, `lockfile`, `env`,
    `signing`, `registry`, `harden`, …).
- Cross-platform: Windows (`msvcrt`) and POSIX (`flock`) must both work.
- Never log or commit secrets/keys. Signing keys are user-owned files.

## Extending the architecture

The four pillars and their invariants are documented in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and enforced by
`tests/test_pillars.py`. Notably:

1. New package domain → add it to `nupm.cache.LOCAL_STORE_DIRS` **and** register
   a handler; the conformance test fails until they agree.
2. New requirement syntax → extend `VersionConstraint` and add a case to the
   constraint-language tests.
3. New host attribute → record it in the lockfile but keep it out of
   `contentHash`.

## Versioning & release semantics (strict)

- **No patch releases.** There is no `1.4.1`, `1.4.2`, … — a stable line is
  exactly one tag (`v1.4`). Fixes land on `main` and ship with the next minor
  (`v1.5`), or via an `rN` tag when they are critical security fixes (below).
- **`bN` betas (e.g. `v1.4-b1`, `-b2`, `-b3`) are pure internal testing
  builds.** They exist to exercise the release pipeline and let the team
  dogfood; they are never announced as user-facing releases and issues should
  not be filed against them.
- **`rN` tags (e.g. `v1.4-r1`, `-r2`) exist only for critical security
  patches** — an actively exploited vulnerability or data-loss bug that
  cannot wait for the next minor. Anything else is rejected at review.
  An `rN` contains exactly one cherry-picked fix on top of the stable tag,
  nothing more.
- Everything else rides `main` → next minor. Keep `pyproject.toml`, `pixi.toml`
  and `nupm/__init__.py` in sync with the tag (CI validates them); use
  `scripts/prepare_stable.py --commit` when cutting a stable.

## Commit & PR hygiene

- Small, reviewable commits with imperative messages
  (e.g. `add: nupm sbom command`, `fix: reject space-separated AND`).
- Update `CHANGELOG.md` and the relevant `docs/` / `README.md` sections.
- Do not commit build artifacts, `.novium/`, caches, or keys
  (see `.gitignore` / `.dockerignore`).
