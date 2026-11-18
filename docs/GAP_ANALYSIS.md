# NUPM Gap Analysis — Four Pillars & Developer Experience

> Scope: audit of `nupm` **v0.1** (commit state at time of writing) against the four
> pillars of production-grade software distribution and the five DX requirements.
> Every finding carries `file:line` evidence. Scores are 0–5 (5 = production-grade,
> 0 = absent). This document is the justification for the v1.0 work tracked in the
> changelog; it is a living artifact, not a one-off.

## Scorecard

| Pillar | v0.1 score | Verdict |
| :--- | :---: | :--- |
| 1. Dependency Resolution (SAT / backtracking) | **2 / 5** | Greedy, no backtracking — fails on satisfiable graphs |
| 2. Deterministic Lockfiles | **3 / 5** | Atomic + checksummed, but **not byte-reproducible**; no platform markers |
| 3. Environment Isolation | **2 / 5** | Project store exists; **no venv, no activation, no env vars** |
| 4. Binary & Source Distribution | **2 / 5** | Downloads archives, but **no arch/tag selection, no source-build fallback** |

| DX requirement | v0.1 | Evidence |
| :--- | :---: | :--- |
| Instant speed | 2 / 5 | Global cache + atomic writes, but **serial** downloads |
| Cross-platform consistency | 2 / 5 | No platform/arch identity in lockfile or registry |
| Non-Python baggage | 3 / 5 | `cabi`/`hardware` handlers exist; no runtime/toolchain provisioning |
| Unified toolchain | 5 / 5 | Single `nupm` covers init→install→build→run→test→harden |
| Declarative + safety rails | 3 / 5 | Declarative manifest; readable errors, but no unsat-cause explanations |

---

## Pillar 1 — Dependency Resolution

**What v0.1 has.** A greedy, single-pass resolver: `DependencyResolver.resolve`
(`nupm/resolver.py:69`). It pops requirements from a FIFO queue (`nupm/resolver.py:124`),
picks the **newest** satisfying version (`nupm/resolver.py:170`), and once a package is
chosen it is never reconsidered.

**Gap 1.1 — No backtracking (CRITICAL).** The moment a later constraint contradicts an
already-chosen version, the resolver raises instead of trying an older, compatible
combination:

```python
# nupm/resolver.py:181
raise ResolverError(
    f"Version conflict for package '{key}': already resolved to {existing.version}, "
    f"but constraint '{req}' needs {selected_version}. ...")
```

This is a correctness bug for real graphs. Example that greedy **cannot** solve but a
backtracking solver can:

- root requires `A` (any)
- `A@2.0.0` requires `B@^2.0.0`
- root requires `B@^1.0.0`
- `A@1.0.0` requires `B@^1.0.0`

Greedy picks `A@2.0.0`, then fails on `B@^1.0.0` and raises, even though `A@1.0.0` + `B@1.x`
satisfies everything. There is no SAT/backtracking layer anywhere in the package
(`rg backtrack` → 0 hits).

**Gap 1.2 — Constraint sets are not tracked (HIGH).** Only the single constraint that
caused a conflict is reported (`nupm/resolver.py:183`); the full accumulated requirement
list per package (which a real solver uses for conflict-driven clause learning) is only
kept ad hoc in `seen_reqs` (`nupm/resolver.py:89`).

**Gap 1.3 — Two overlapping conflict paths (MED).** Conflict handling is duplicated at
`nupm/resolver.py:173-188` and again at `nupm/resolver.py:208-214`, making the semantics
hard to reason about.

**Target.** A depth-first search over candidate versions with chronological backtracking
(default = newest-first, so existing resolutions are unchanged), cycle detection preserved,
and a human-readable unsatisfiable explanation. Ships as `nupm/solver.py` (v1.0).

---

## Pillar 2 — Deterministic Lockfiles

**What v0.1 has.** `Lockfile` (`nupm/lockfile.py:42`) records `version`, `kind`, `source`,
`checksum`, transitive `dependencies` and `options` per package, with atomic writes
(`nupm/lockfile.py:59`) and a coherence check (`nupm/lockfile.py:115`).

**Gap 2.1 — Not byte-reproducible (CRITICAL).** The serialized file embeds a wall-clock
timestamp on every write (`nupm/lockfile.py:46` → `to_dict` at `nupm/lockfile.py:50`), so
two `nupm install` runs of an unchanged project produce **different bytes**. This directly
violates the "matches … down to the byte" promise in the README (§1) and makes lockfile
diffing noisy in CI.

**Gap 2.2 — No content identity / integrity self-check (HIGH).** Nothing inside the lockfile
lets a consumer verify that the file it received is internally consistent; `verify_checksums`
(`nupm/lockfile.py:115`) only checks that individual checksum strings are non-empty.

**Gap 2.3 — No platform/arch markers (HIGH).** The lockfile has no record of the OS or CPU
architecture it was resolved for, so a single lock cannot express "the same logical project
resolves to a different wheel on arm64 vs x86_64". Cross-platform reproducibility (DX #2) is
therefore unverifiable.

**Gap 2.4 — Archive-hash vs tree-hash ambiguity (MED).** Cached packages record the *archive*
hash (`nupm/cache.py:117`) while `cache verify` re-hashes the extracted *tree* and openly
admits the mismatch (`nupm/cache.py:224-226`), so "verify" cannot actually prove content
integrity.

**Target.** Add a timestamp-independent `contentHash`, `platform`/`arch` markers, and a
`nupm lock verify` command that recomputes the hash and detects drift (v1.0).

---

## Pillar 3 — Environment Isolation

**What v0.1 has.** Per-project stores under `.novium/…` — e.g. `lang_handler.py:24`
(`.novium/packages/<name>/<version>`) and `python_handler.py:24`
(`.novium/python/<name>/<version>`). Handlers copy from the global cache into the project
store, which is a form of separation.

**Gap 3.1 — No Python virtual environment is ever created (CRITICAL).** The Python handler
writes a `requirements.lock.txt` and calls itself "pip / virtualenv integration"
(`nupm/handlers/python_handler.py:48-58`), but `rg venv` finds no `python -m venv` call
anywhere. Dependencies are "isolated" only by directory convention, not by an interpreter
environment.

**Gap 3.2 — No activation / environment materialization (HIGH).** There is no generated
`activate` script and no env-var map (`PATH`, `PYTHONPATH`, `LD_LIBRARY_PATH`/`DYLD_LIBRARY_PATH`,
`NOVIUM_*`). `rg activate` → 0 hits. A developer cannot enter the isolated environment with a
single command; the link map (`.novium-cdeps.json`, `cabi_handler.py:113`) is the only bridge,
and only for the C toolchain.

**Gap 3.3 — Global cache is shared, mutable, per-user (MED).** `PackageCache.default_cache_root`
(`nupm/cache.py:42`) is a single shared root; `store_archive` deletes and re-extracts in place
(`nupm/cache.py:107-111`), so a concurrent install can perturb another project's build.

**Target.** `nupm env create` materializes `.novium/env/` with an env descriptor, activation
scripts for PowerShell/bash/CMD, an optional real venv for `python` deps, and a `nupm run`
wrapper that applies the environment (v1.0).

---

## Pillar 4 — Binary & Source Distribution

**What v0.1 has.** `PackageRegistry.download_package` (`nupm/registry.py:75`) fetches a single
archive URL and verifies its sha256; `ProjectBuilder` (`nupm/builders.py:27`) builds the
*current project* via CMake/Cargo/Go/pip.

**Gap 4.1 — No architecture/tag-aware artifact selection (CRITICAL).** The registry schema
(`examples/sample_registry/registry.json`) exposes exactly one `url` + `sha256` per version.
There is no notion of `manylinux_2_17_x86_64` vs `macosx_11_0_arm64` vs `win_amd64`, no
universal/pure-python fallback, and no source `sdist`. `rg platform` in `nupm/` → only
`sys.platform` in `cache.py:48` (cache root choice) — nothing about artifact matching.

**Gap 4.2 — No host-target detection (HIGH).** Nothing computes the host triple
(`sys.platform`, `platform.machine()`); there is no `platform_tag` module. Cross-platform
consistency (DX #2) is therefore impossible to deliver.

**Gap 4.3 — No source-build fallback for dependencies (HIGH).** If no prebuilt binary exists
for the OS/arch, `execute_install` (`nupm/cli.py:116-128`) simply warns and moves on
(`nupm/cli.py:124`). There is no path that compiles a dependency from source; only the current
project benefits from `ProjectBuilder`.

**Target.** Add `nupm/platform_tag.py` (host triple + wheel-style tags), artifact selection
(binary > universal > sdist) in the install path, and a `--source` fallback that builds a
dependency from source via the detected toolchain (v1.0).

---

## DX cross-cutting findings

- **Serial downloads (MED).** `execute_install` installs nodes one at a time in a `for` loop
  (`nupm/cli.py:116`). No thread pool / parallel fetch, so "instant speed" (DX #1) is bounded
  by round-trip latency. (v1.0: parallel fetch stage for cache misses.)
- **Unsat messages are single-cause (MED).** See Pillar 1, Gap 1.2 — readable but not
  complete; a solver-backed explanation is needed (DX #5).
- **Unified toolchain (STRENGTH).** Single `nupm` binary; auto-sync (`nupm/smart.py:72`) and
  the hardening gate (`nupm/harden.py:99`) are genuine DX wins and should be preserved.
- **Safety rails (STRENGTH).** `SecurityError` paths, ZipSlip defense (`nupm/security.py:49`),
  command guards (`nupm/smart.py:116`) and atomic stamps (`nupm/smart.py:51`) are above-average.

---

## Remediation summary (v1.0)

| Gap | Severity | Fix | Artifact |
| :--- | :--- | :--- | :--- |
| 1.1 No backtracking | CRITICAL | DFS + chronological backtracking solver | `nupm/solver.py` |
| 1.2/1.3 Constraint tracking & dup paths | HIGH/MED | Constraint-set tracking, single conflict path | `nupm/solver.py`, `nupm/resolver.py` |
| 2.1 Not reproducible | CRITICAL | `contentHash` excludes timestamp | `nupm/lockfile.py` |
| 2.2 No integrity self-check | HIGH | `nupm lock verify` recomputes hash | `nupm/lockfile.py`, `nupm/cli.py` |
| 2.3 No platform markers | HIGH | `platform`/`arch` fields | `nupm/lockfile.py` |
| 3.1/3.2 No venv / activation | CRITICAL/HIGH | `nupm env create` + activation scripts | `nupm/env.py`, `nupm/cli.py` |
| 4.1/4.2 No artifact/tag selection | CRITICAL/HIGH | Host tags + artifact ranking | `nupm/platform_tag.py` |
| 4.3 No source fallback | HIGH | `--source` dependency build | `nupm/cli.py`, `nupm/platform_tag.py` |
| DX parallel fetch | MED | ThreadPool fetch stage | `nupm/cli.py` |

---

## v1.1 status update

> The analysis above is the historical v0.1 audit; its scores and `file:line`
> evidence are left untouched. This section records how the v1.0/v1.1 remediation
> work actually landed.

**Critical gaps now closed:**

- **Backtracking solver** — `nupm/solver.py` provides DFS with chronological
  backtracking (newest-first), cycle detection, and unsatisfiable explanations;
  `nupm/resolver.py` is the stable façade. (Gap 1.1)
- **Deterministic contentHash lockfile** — `nupm/lockfile.py` hashes pins only
  (excluding `generatedAt`/host markers), writes byte-identical files by default,
  and `nupm lock verify` recomputes the hash to detect drift. Schema is v2, with
  v1 still readable. (Gaps 2.1, 2.2)
- **Environment isolation & activation** — `nupm/env.py` materializes
  `.novium/env/` with an `env.json`, `activate.{ps1,sh,cmd}` scripts, an optional
  real Python venv, and a `nupm env run` wrapper. (Gaps 3.1, 3.2)
- **Platform tags / artifact selection** — `nupm/platform_tag.py` computes the
  host triple and ranks artifacts (host-matching binary > universal > source),
  with an explicit `--source`/`--no-source` fallback. (Gaps 4.1, 4.2, 4.3)
- **Parallel fetch** — cache-miss downloads run through a bounded thread pool
  (`--jobs`), with size limits and retries. (DX instant speed)
- **Workspace graph** — `nupm workspace graph` renders the member dependency
  graph (`dot`/`mermaid`/`json`), and `workspace build` honors topological order.
- **Shell integration** — `nupm shell init <shell>` generates/installs shim
  overrides and `NOVIUM_*` env vars, and `nupm novium <args...>` exposes the full
  family umbrella CLI while `novium` is now a pure build/run/test/lint runner.

**Still open:**

- **No public package ecosystem / registry index.** NUPM still relies on local or
  embedded registries and upstream index translation (`nupm index`); there is no
  hosted public NUPM package index or published ecosystem to browse.
- **Uneven test coverage in the install/resolve core.** Overall coverage has
  improved substantially, but edge cases in the solver and install engine remain
  unevenly covered; the coverage floor still tracks the current suite rather than
  a uniform per-module target.
