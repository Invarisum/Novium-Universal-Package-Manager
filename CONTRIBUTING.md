# Contributing to NUPM

Thanks for helping improve the Novium Universal Package Manager.

## Getting started

```powershell
python -m pip install -e ".[dev,signing]"   # ruff, mypy, coverage, hypothesis, pre-commit, cryptography
python -m pytest tests -q                  # 2,193 tests + 490 subtests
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

## Commit & PR hygiene

- Small, reviewable commits with imperative messages
  (e.g. `add: nupm sbom command`, `fix: reject space-separated AND`).
- Update `CHANGELOG.md` and the relevant `docs/` / `README.md` sections.
- Do not commit build artifacts, `.novium/`, caches, or keys
  (see `.gitignore` / `.dockerignore`).
