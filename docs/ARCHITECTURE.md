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

## Cross-cutting — Supply chain & integrity (`nupm/signing.py`, `nupm/registry.py`)

**Guarantee:** an artifact that reaches an install path has been authenticated
end-to-end when the consumer asks for it, and a signature failure is *fatal*.

**Invariants**
- Trust flows from a **signed registry index**: the signature covers a canonical
  JSON serialization of every package's `sha256`, so the catalog (and therefore
  each downloaded archive's hash) is tamper-evident.
- `--require-signature` **fails closed** — an unsigned/invalid index raises
  `RegistrySignatureError`, which `_load_registry_index` re-raises rather than
  degrading to the cache (`tests/test_signing.py::TestRegistryFailClosed`).
- A per-package `signature` is verified when present (defense-in-depth); the
  index signature is the authority, so packages need not carry their own.
- The `TrustStore` is **TOFU**: the first key for a publisher is pinned and a
  later key change is refused unless explicitly trusted (`keygen`/`sign-index`/
  `trust`). A legitimate rotation is an explicit, audited action
  (`TrustStore.rotate_publisher` / `nupm trust rotate`) that **will not**
  establish a pin for an unknown publisher — rotation can never bootstrap trust
  it did not already have (`tests/test_signing.py`).
- Downloads are size-bounded and retried; cache and registry writes are
  advisory-locked (`nupm/locking.py`) and atomic.

Signing is optional (`nupm[signing]`); without `cryptography` NUPM degrades
cleanly to checksum-only verification.

## Cross-cutting — Content-addressed store & provenance (`nupm/cas.py`, `nupm/sbom.py`)

**Guarantee:** identical package content is stored once globally and shared by
hardlink, and the resolved dependency set can be exported as a reproducible,
standards-based SBOM.

**Invariants**
- `ContentStore` addresses extracted trees by `hash_tree()` (deterministic
  sorted-relpath SHA-256). `put_tree` is idempotent and atomic (private temp +
  rename); `link_into` hardlinks every file and transparently falls back to a
  byte copy when linking is impossible (cross-volume/non-NTFS).
- Objects are immutable by convention and written under the cache `FileLock`,
  so concurrent installs cannot corrupt or half-write one
  (`tests/test_cas.py`).
- Store directories record `contentHash`, so `nupm cache verify` can re-hash the
  tree and *detect* tampering rather than only checking a checksum is present.
- `nupm sbom` derives a **CycloneDX 1.5** or **SPDX 2.3** document from the
  lockfile; the serial/nonce is a deterministic hash of the pins (no random
  UUID, no timestamp unless `--timestamp`), so the SBOM is byte-reproducible and
  diffable. `--workspace` merges per-member documents into one, linking members
  from a workspace root; `licenses --allow/--deny` gates a license policy over
  the same inventory (`tests/test_sbom.py`).
- `ContentStore.prune()` / `PackageCache.gc()` implement mark-and-sweep GC:
  objects referenced by no store's `contentHash` (and incomplete `.tmp-*`
  fetches) are removed, with a `--dry-run` preview (`tests/test_cas.py`).

## Cross-cutting — Hermetic installs & vulnerability audit (`nupm/install.py`, `nupm/audit.py`)

**Guarantee:** the resolved set can be installed with no re-resolution and no
network, and every locked package is checked against offline advisory data.

**Invariants**
- `nupm install --frozen` rebuilds the plan straight from the lockfile in
  dependency order (`_nodes_from_lock`) and performs **no** re-resolution; it
  refuses to run when `_frozen_problems()` finds manifest drift (fingerprint or
  `contentHash` mismatch, or a declared dependency absent from the lock).
- `--offline` skips the registry index and every fetch; the install fails loudly
  on any artifact not already in the cache (`NOVIUM_FROZEN` / `NOVIUM_OFFLINE`
  are honoured too). `--frozen --offline` together are hermetic.
- `nupm/audit.py` matches locked packages against bundled advisory records
  (OSV-inspired) plus any supplied via `--advisories`/`NOVIUM_ADVISORIES`, using
  the same `VersionConstraint` matcher as resolution; a match fails the audit
  (`tests/test_audit.py`).

## Infrastructure as Code

The dev/CI environment is declared in `pixi.toml`, `pyproject.toml`,
`docker-compose.yml` and `Dockerfile`. It is **validated in-tree** by
`nupm/harden.py::audit_iac()` (run as part of `nupm h`) and by
`tests/test_iac.py`, so the IaC is machine-checked even where the `pixi` and
`docker` binaries are absent. The checks assert required structure and keep the
`pixi.toml` and `pyproject.toml` versions in lockstep; `docker compose config`
remains the authoritative Docker check when available.

## Module layout

The CLI is split so the install core has no dependency on argparse:

- `nupm/cli.py` — argparse front-end (`main`), re-exports `execute_install`,
  `parse_package_spec` and every `cmd_*` for backwards compatibility.
- `nupm/commands.py` — one `cmd_*` handler per subcommand.
- `nupm/install.py` — the engine: `execute_install` plus artifact selection and
  the registry-index loader. `nupm/smart.py` and the `b`/`r`/`t` actions call
  it directly.
- `nupm/cas.py` — content-addressed object store (`hash_tree`, `ContentStore`)
  used by `nupm/cache.py`; `nupm/sbom.py` — CycloneDX/SPDX SBOM + license
  inventory & policy; `nupm/audit.py` — offline advisory scan;
  `nupm/signing.py` — Ed25519 + TOFU trust store.

Version has a **single source of truth**: `nupm.__version__` is read from the
installed distribution metadata (`importlib.metadata`) with a fallback for
source checkouts; `pyproject.toml` is the canonical declaration (kept in
lockstep with `pixi.toml` by `tests/test_iac.py`).

Static quality gates: `ruff` (lint), `mypy` (`nupm` package) and `coverage`,
all configured in `pyproject.toml` and enforced by `.github/workflows/ci.yml`;
`.pre-commit-config.yaml` reproduces the same gates as local commit/push hooks.

**Transactional installs.** `nupm add` applies the new requirement to an
in-memory manifest, resolves and installs, and only then writes `novium.json`
and the lockfile (`nupm/install.py`). A failure at any earlier step leaves the
on-disk manifest unchanged — manifests are never partially edited.

## Adding a pillar-conformant feature

1. New package domain? Add it to `LOCAL_STORE_DIRS` **and** register a handler;
   the conformance test fails until the two agree.
2. New requirement syntax? Extend `VersionConstraint` and add an atom to
   `TestConstraintLanguage`.
3. New host attribute? Record it in the lockfile but keep it **out** of
   `contentHash`.
