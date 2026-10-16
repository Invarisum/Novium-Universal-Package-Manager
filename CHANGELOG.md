# Changelog — Novium Universal Package Manager (NUPM)

All notable changes to the Novium Universal Package Manager are documented here.

## [1.1.0] — Four Pillars & Environment Isolation

Closes the gaps identified in [`docs/GAP_ANALYSIS.md`](docs/GAP_ANALYSIS.md).

### Added — Backtracking dependency solver (Pillar 1)
- `nupm/solver.py`: depth-first search over candidate versions with
  chronological backtracking. Prefers the newest satisfying version (so prior
  resolutions are unchanged) but rewinds on conflict instead of failing.
- Constraint sets are tracked per package; unsatisfiable graphs raise a
  human-readable error naming the conflicting package and its requirements.
- `nupm/resolver.py` now delegates to the solver behind the unchanged
  `DependencyResolver.resolve` / `ResolutionPlan` / `ResolvedNode` API.

### Added — Deterministic, self-verifying lockfiles (Pillar 2)
- `novium.lock.json` gains `contentHash` (sha256 over the resolved pins,
  timestamp-independent), plus `platform`, `arch` and `python` host markers.
- `Lockfile.verify_content_hash()` recomputes and compares the hash so a
  hand-edited lockfile is detected.
- New `nupm lock verify|hash|show` commands.

### Added — Isolated environments (Pillar 3)
- `nupm/env.py` + `nupm env create|show|activate|clean`: materializes
  `.novium/env/` with `env.json`, `activate.ps1`/`activate.sh`/`activate.cmd`,
  and an optional real Python virtualenv (`--venv`).
- `apply_to_environ()` for executing inside the isolated environment.

### Added — Platform-aware distribution (Pillar 4)
- `nupm/platform_tag.py`: host triple + wheel-style tag detection and
  artifact ranking (exact platform binary > universal wheel > source archive).
- Registry entries may advertise an `artifacts` list; the installer selects the
  best host match, falls back to building from source (`--source`, default on;
  disable with `--no-source`), and fetches archives in parallel (`--jobs`).

### Added — Infrastructure as Code
- `Dockerfile`, `docker-compose.yml` (upm / ci / registry services) and
  `pixi.toml` define the dev & CI environments declaratively.

### Hardened — Foundation guarantees (single source of truth + conformance suite)
- `nupm/cache.py`: `LOCAL_STORE_DIRS` + `local_store_dir()` are now the single
  canonical store layout. Handlers, `nupm env` and `nupm verify` all resolve
  stores through it, fixing an env bug where `model`/`dataset`/`crate`/`skill`/
  `hardware` packages were pointed at the wrong directory.
- `nupm/manifest.py`: `VersionConstraint` now supports compound expressions —
  conjunction (`&&` / `,`), disjunction (`||`) and negation (`!=`), plus `=`.
- `nupm/lockfile.py`: **deterministic by default** — `generatedAt` is omitted
  unless opted in (`NOVIUM_LOCK_TIMESTAMP=1` or `reproducible=False`), so
  identical pins serialize to byte-identical files. Schema bumped to
  `lockfileVersion: 2` (v1 files still load; `NOVIUM_LOCK_DETERMINISTIC=1`
  still honored).
- `nupm/harden.py`: `audit_iac()` validates declared Infrastructure as Code
  (`pixi.toml`, `pyproject.toml`, `docker-compose.yml`, `Dockerfile`) in-tree —
  no `pixi`/`docker` binary required. Wired into `nupm h` as check #7.
- `pixi.toml`: version realigned to 1.1.0 and kept in lockstep with
  `pyproject.toml` by a test.
- `docs/ARCHITECTURE.md`: pillar→module→invariant contract.
- `tests/test_pillars.py`: conformance guard enforcing the pillar invariants
  (handler/store-map agreement, env exposes real stores, lockfile
  reproducibility, solver topological order, constraint completeness).
- `tests/test_iac.py`: machine-validates the IaC (TOML/YAML structure, version
  lockstep, `Dockerfile` `FROM`, and `nupm h` IaC findings).

### Added — Tests
- `tests/test_solver.py`, `tests/test_lockfile.py`, `tests/test_env.py`,
  `tests/test_platform.py`, `tests/test_pillars.py`, `tests/test_iac.py`; full
  suite now **108 tests, all passing**.

### Changed — Documentation
- README rebranded to v1.1 with a new "Four Pillars" section (§4.3) and an
  Infrastructure-as-Code section (§4.4).

## [1.0.0] — Novium Universal Package Manager v1.0

First unified release covering the entire Novium software stack.

### Added — Tiny commands
- One-letter commands usable from **every** member folder through the bundled
  `nupm.py` shim: `nupm i` (install), `nupm b` (build), `nupm r` (run),
  `nupm t` (test), `nupm up` (update), `nupm h` (harden) — plus full-name
  aliases `build`, `run`, `test`, `install`-family, `self-update`/`up-self`.
- `nupm r -- <args>` forwards arguments to the application.
- Manifest-driven execution: `ecosystem.nupm.build` / `ecosystem.nupm.run`
  (fallback: CMake / Cargo / Go / Python / `.nvm` auto-detection).

### Added — Self-syncing builds
- `nupm/smart.py`: dependency auto-sync before every `b`/`r` using lockfile
  mtime **and** a sha256 `manifestFingerprint` stored in `novium.lock.json`.
- `nupm/actions.py`: `do_build()` / `do_run()` orchestration.
- Empty manifests now still write a deterministic empty lockfile so the
  fingerprint mechanism can settle.

### Added — Self-update
- `nupm/selfupdate.py`: `nupm self-update` (alias `up-self`); `b`/`r` print an
  update notice. Trust gate `usable_release()` requires a well-formed semver
  **and** a `sha256` on the registry entry; `NOVIUM_OFFLINE=1` disables all
  registry contact; `NOVIUM_NO_SELF_UPDATE=1` silences the notice.

### Added — Hardening gate
- `nupm/harden.py` + `nupm harden` (alias `h`): audits manifest schema,
  lockfile checksums + fingerprint freshness, declared-command sanity
  (NUL/newline/length/deny-listed payloads), global cache integrity,
  workspace contract findings and registry scheme allow-list; exits non-zero
  on CRITICAL/HIGH findings (`--no-workspace` to skip monorepo checks).

### Hardened
- Command execution (`_run_shell`): rejects NUL bytes, embedded newlines and
  commands > 4096 chars; wall-clock timeout via `NOVIUM_CMD_TIMEOUT`
  (default 600 s, clamped 10–86400, exit 124 on timeout).
- Runtime argument injection: `quote_args()` quotes every forwarded arg
  per-OS; args with NUL/newline are refused.
- Executable confinement: auto-launched CMake artifacts must resolve inside
  `build/` (symlink escape blocked).
- Build profile validation: `--profile` restricted to `release|debug`.
- Atomic lockfile fingerprint stamps (temp file + `replace`, cleanup on failure).
- Registry scheme allow-list in harden: only `http`/`https`/`file` (local and
  Windows drive paths remain valid).
- Graceful `Ctrl+C` handling (exit code 130).

### Changed — Documentation
- README branded as **Novium Universal Package Manager v1.0**: headline
  features, full 36-command reference (§4.1), v1.0 mechanism docs (§4.2),
  11-point hardened security architecture (§9), 61-test suite matrix (§10).
- Workspace contract (`novium.workspace.json`) now lists the tiny commands
  and the harden gate under `contracts.nupm`.

### Tests
- `tests/test_smart.py` (13 tests) and `tests/test_hardening.py` (18 tests);
  full suite: **61 tests, all passing**, alongside the original 29.
