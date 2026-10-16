# NUPM Architecture — The Four Pillars as a Foundation

NUPM (Novium Universal Package Manager) is built on four pillars. This document
is the **contract** for those pillars: what each one guarantees, which module
owns it, and the invariants that other code is allowed to rely on. The
invariants are enforced by `tests/test_pillars.py`; if a change breaks a
contract, that suite fails.

```
manifest / registry
        │
        ▼
   [1] SOLVER ──────────► resolution plan (topologically ordered)
        │
        ▼
   [2] LOCKFILE ────────► novium.lock.json (pinned, hashed, reproducible)
        │
        ├──────────────► [3] ENV   ──► .novium/env (isolated activation)
        │
        ▼
   [4] DISTRIBUTION ─────► host artifact selected → installed into stores
```

## Pillar 1 — Dependency resolution (`nupm/solver.py`, `nupm/resolver.py`)

**Guarantee:** for any satisfiable set of dependency requirements, produce a
consistent, topologically ordered resolution plan; for unsatisfiable input,
produce an explanation instead of a partial/wrong answer.

**Invariants**
- Output is **topologically ordered** — every dependency appears before its
  dependent (`test_dependencies_ordered_before_dependents`).
- Backtracking (not greedy): a higher root version that fails down-tree is
  rejected in favour of a lower one that satisfies all constraints.
- Newest-first preference, cycle detection, and a bounded `max_steps` guard.
- The constraint language is complete enough for real graphs: caret/tilde/
  comparison/equality **and** conjunction (`&&`/`,`), disjunction (`||`),
  negation (`!=`). See `nupm/manifest.py::VersionConstraint` and
  `TestConstraintLanguage`.

`nupm/resolver.py` is the stable public façade (`DependencyResolver`,
`ResolutionPlan`, `ResolvedNode`, `node_key`) and delegates to the solver, so
callers never depend on solver internals.

## Pillar 2 — Deterministic lockfiles (`nupm/lockfile.py`)

**Guarantee:** a pin set always hashes to the same `contentHash`, independent of
when or where it was produced, and can be written byte-for-byte reproducibly.

**Invariants**
- `contentHash` covers pins only — it **excludes** `generatedAt`, `platform`,
  `arch`, and `python`, so the hash is machine- and time-independent.
- Host context (`platform`/`arch`/`python`) is recorded for diagnostics but is
  not part of the identity hash.
- `verify_content_hash()` recomputes and compares; `nupm lock verify` uses it.
- Serialisation is **deterministic by default**: no wall-clock `generatedAt` is
  written unless explicitly requested (`NOVIUM_LOCK_TIMESTAMP=1` /
  `reproducible=False`), so identical inputs yield **byte-identical files**
  (`TestLockfileReproducibility`). Current schema is `lockfileVersion: 2`;
  v1 files still load.

## Pillar 3 — Environment isolation (`nupm/env.py`)

**Guarantee:** a project's dependencies are consumable through a generated,
per-project environment that points **only** at that project's stores.

**Invariants**
- There is exactly one canonical store layout, `nupm.cache.LOCAL_STORE_DIRS`,
  mapping each domain to `<project>/.novium/<subdir>`:

  | kind | subdir | | kind | subdir |
  |------|--------|-|------|--------|
  | lang, cabi | `packages` | | python | `python` |
  | model | `models` | | skill | `skills` |
  | dataset | `datasets` | | hardware | `hardware` |
  | crate | `crates` | | | |

- Every handler, `nupm env`, and `nupm verify` resolve stores through
  `local_store_dir(...)`; handlers cannot drift from the map
  (`TestStoreMapConformance`).
- Generated `env.json` + `activate.{ps1,sh,cmd}` are ASCII-only and expose the
  real stores on `PYTHONPATH`/`PATH` etc. (`TestEnvExposesRealStores`).

## Pillar 4 — Distribution (`nupm/platform_tag.py`, `nupm/handlers/`)

**Guarantee:** install the correct artifact for the host, or fall back to
building from source deterministically.

**Invariants**
- `select_artifact()` filters candidates by OS/arch/tag compatibility and
  prefers a host-matching binary over a non-matching one and over source.
- The chosen artifact is recorded in the lockfile alongside its checksum, so a
  reinstall is reproducible.
- Source fallback is explicit (`--source`/`--no-source`) and never silent about
  failure.

## Adding a pillar-conformant feature

1. New package domain? Add it to `LOCAL_STORE_DIRS` **and** register a handler;
   the conformance test fails until the two agree.
2. New requirement syntax? Extend `VersionConstraint` and add an atom to
   `TestConstraintLanguage`.
3. New host attribute? Record it in the lockfile but keep it **out** of
   `contentHash`.
