# Novium Universal Package Manager (NUPM) v1.0

> **The unified package, dependency, and asset manager engineered for everything in the Novium Software Stack.**
>
> **Release:** Novium Universal Package Manager **v1.0** (`novium_upm` 1.0.0 / edition 2024)
> **Headline features:**
> - **One-shot CI gate** — `nupm ci` (alias `check`) runs sync → build → test → harden → lock → audit → sbom and reports a per-stage verdict, with `--json` for machines.
> - **Workspace-aware every command** — `b`/`r`/`t`/`test`/`stress`/`clean`/`lint` accept `--software NAME` (key, folder, or path) and run each member's *declared* task from `ecosystem.nupm`.
> - **Workspace graph & targeted build** — `nupm workspace graph [--format dot|mermaid|json]` renders the member dependency graph; `nupm workspace build [member|--members A,B]` builds a subset in topological order.
> - **Versioned license policy** — commit `.novium/policy.json` (or `policy.licenses` in `novium.json`) to gate `nupm licenses` per project.
> - **SBOM diff & workspace outdated** — `nupm sbom --diff A B` reports added/removed/changed components (fails on drift); `nupm outdated --workspace` surveys every member.
> - **Portable cache** — `nupm cache export/import` moves a warm package cache between machines/CI runners.
> - **Isolated runs & shell completion** — `nupm env run -- <cmd>` executes inside the isolated environment; `nupm completion bash|zsh|powershell` prints a completion script.
> - **Built-in downloader** — `nupm fetch` (alias `download`) pulls files from file/http(s) URLs with checksum verification, size caps, retries, and `Range` resume; the C/C++ backend discovers headers/libraries and emits `pkg-config`.
>
> **Supply chain, isolation & platform distribution:**
> - **Backtracking solver** — dependency resolution is now a depth-first search with chronological backtracking, so satisfiable graphs the old greedy resolver rejected now resolve, with human-readable unsatisfiable explanations.
> - **Deterministic, self-verifying lockfiles** — a timestamp-independent `contentHash` plus `platform`/`arch`/`python` markers; `nupm lock verify` recomputes the hash and detects tampering.
> - **Isolated environments** — `nupm env create` materializes `.novium/env/` with an optional real Python venv and `activate.ps1` / `activate.sh` / `activate.cmd` activation scripts.
> - **Platform-aware binary & source distribution** — host-tag detection selects the right wheel/binary, and `--source` compiles a dependency from source when no prebuilt artifact fits the OS/CPU.
> - **Parallel fetch** — cache-miss archives are downloaded concurrently (`--jobs`).
> - **Supply-chain signing** — Ed25519 signed indexes/archives with a TOFU trust store; `--require-signature` fails closed (`nupm keygen | sign-index | trust`).
> - **SBOM & supply chain** — `nupm sbom` emits a byte-reproducible CycloneDX 1.5 **or SPDX 2.3** document (and can aggregate a whole workspace); `nupm licenses` gates the license policy (`--allow`/`--deny`/`--strict`); `nupm audit` runs an offline OSV-style vulnerability scan.
> - **Hermetic installs** — `nupm i --frozen --offline` installs verbatim from the lockfile with no network, failing on drift or a cache miss.
> - **Content-addressed cache** — package trees are stored once and hardlinked into each project (`nupm cache objects`), deduplicating shared dependencies on disk; `nupm cache gc` reclaims unreferenced objects.
>
> **Foundation & developer experience:**
> - **Tiny commands** — `nupm i | b | r | t | up | h` (plus full-name aliases) work in *every* member folder via the bundled `nupm.py` shim.
> - **Self-syncing builds** — `b` and `r` detect stale dependencies (manifest fingerprint vs. `novium.lock.json`) and run `install` automatically before doing anything else.
> - **Self-update** — `nupm self-update` upgrades the manager itself from a registry release that is semver-well-formed **and** sha256-signed; `b`/`r` print a notice when a new release exists.
> - **Hardening gate** — `nupm h` audits manifest, lockfile, declared commands, package cache and workspace contracts, and fails on CRITICAL/HIGH findings.

```
                                  ┌───────────────────────────────┐
                                  │  Novium Universal Package     │
                                  │        Manager (nupm)         │
                                  └───────────────┬───────────────┘
                                                  │
          ┌───────────────────────┬───────────────┼───────────────┬───────────────────────┐
          ▼                       ▼               ▼               ▼                       ▼
  ┌───────────────┐       ┌───────────────┐ ┌───────────┐ ┌───────────────┐       ┌───────────────┐
  │  Novium Lang  │       │  Native C ABI │ │ AI Models │ │ RAG Datasets  │       │ Agent Skills  │
  │ .nvm/.nvi/.nvw│       │  Runtime/Emu  │ │ GGUF/LLM  │ │ Embeddings/FAISS │    │ MCP / Hermes  │
  └───────────────┘       └───────────────┘ └───────────┘ └───────────────┘       └───────────────┘
          │                       │               │               │                       │
          └───────────────────────┴───────────────┼───────────────┴───────────────────────┘
                                                  ▼
                                 ┌─────────────────────────────────┐
                                 │      Single Package Cache       │
                                 │   %APPDATA%/novium/pkg (Win)    │
                                 │      ~/.novium/pkg (POSIX)      │
                                 └─────────────────────────────────┘
```

---

## 1. Overview & Vision

The Novium software stack spans multiple execution paradigms:
1. **Frontend Language**: `.nvm` compiler, `.nvi` interpreter, `.nvw` web transpiler.
2. **Host Runtime**: C++20 `libnovium_runtime`, 7 pillars (JIT/GC/DAG/IO/Stack/Sandbox/Pkg), and C ABI (`novium_runtime_abi.h`).
3. **Hardware Target**: Cycle-approximate AI-ISA emulator (`libaism_emulator`, `aism_*` ABI).
4. **AI Compiler**: C++ `nvc`, Rust graph compiler, Python `novium_compiler`.
5. **Virtualization Engine**: Rust crates (`novium-virt-*`), RDMA, DMA, `nve` CLI.
6. **RAG Dataset Compiler**: Ingestion pipeline, C++ accelerator extension, vector index stores.
7. **Agent Layer (NoviumMind)**: Agent backend, 90+ tools, Model Context Protocol (MCP), Hermes reasoning.
8. **App Layer (Lifestyle / Gemma-Health-Edge)**: Privacy-first health gateway, local Gemma/Qwen inference, `.nvw` SSR.

Prior to NUPM, dependency handling across these heterogeneous domains was fragmented. **Novium Universal Package Manager (NUPM)** unifies package discovery, version resolution, binary caching, cryptographic integrity, and compilation link maps across the entire stack.

---

## 2. Multi-Domain Package Types

NUPM recognizes and natively handles 8 core package domains:

| Domain | Kind Prefix | Typical Target | Artifacts Handled | Generated Environment Map |
| :--- | :--- | :--- | :--- | :--- |
| **Novium Language** | `lang:` | `Novium Programming language` | `.nvm` bytecode, source libs, `.nvi`, `.nvw` | `.novium/modules.json` |
| **Native C ABI** | `cabi:` | `Novium Runtime`, `Novium Emulator` | `.h`, `.dll`, `.so`, `.a`, `.lib`, symbols | `.novium-cdeps.json` |
| **AI Models** | `model:` | `Novium Lifestyle`, `NoviumMind` | GGUF checkpoints, Safetensors, tokenizers | `.novium/models.json` |
| **RAG Datasets** | `dataset:` | `Novium RAG dataset compiler` | Chunk stores, embedding caches, FAISS | `.novium/datasets.json` |
| **Rust Crates** | `crate:` | `Novium Virtualization engine` | Cargo crates, workspace vendor overrides | `.novium/Cargo.patch.toml` |
| **Python Wheels** | `py:` | `NoviumMind`, `rag_engine` | Wheels, packages, scripts | `.novium/requirements.lock.txt` |
| **Agent Skills** | `skill:` | `NoviumMind` | MCP server configs, Hermes reasoning tools | `.novium/mcp_registry.json` |
| **Hardware Profiles** | `hardware:` | `Novium Emulator` | AI-ISA configurations, ASIC/GPU profiles | `.novium/hardware_targets.json` |

---

## 3. Storage & Workspace Contract

NUPM strictly adheres to the official Novium Workspace Contract:

- **Global Package Cache**:
  - Windows: `%APPDATA%/novium/pkg`
  - Linux / macOS: `~/.novium/pkg`
  - Override via environment: `$env:NOVIUM_CACHE_DIR` or `$env:NOVIUM_PKG_CACHE`
- **Local Project Store**:
  - `<project_root>/.novium/packages/<name>/<version>/`
- **Manifest File**:
  - `novium.json` (or `nupm.json`)
- **Lockfile**:
  - `novium.lock.json` (deterministic, sha256 pinned)

---

## NUPM's Own Runtime & Version Manager

NUPM ships with its own runtime family (the Novium language `.nvm`/`.nvi`/`.nvw`
toolchain and the native `libnovium_runtime`). These are versioned like any other
package and managed with `nupm runtime`:

```
# Install a runtime from a local directory or URL
nupm runtime install novium-lang@1.0.0 /path/to/novium-lang --kind lang --active

# List installed runtimes (* marks active)
nupm runtime list

# Switch the active runtime
nupm runtime use novium-lang@1.0.0 --kind lang

# Show the active runtime
nupm runtime current
```

The active runtime is what `nupm r` / `nupm b` resolve against when building or
running Novium-language projects.

---

## 4. Quickstart

### Installation & Shell Wrappers
NUPM can be installed in three ways:

**1. One-line installer from GitHub releases (recommended)**

Linux / macOS:
```bash
curl -fsSL https://github.com/novium/nupm/releases/latest/download/install.sh | bash
```

Windows (PowerShell):
```powershell
iwr -useb https://github.com/novium/nupm/releases/latest/download/install.ps1 | iex
```

The installer downloads the latest GitHub release (falling back to a shallow git clone),
places NUPM under `~/.novium/nupm` (or `%LOCALAPPDATA%\.novium\nupm`), and drops a `nupm`
shim on `~/.local/bin` (or `%LOCALAPPDATA%\novium\bin`). Add that bin directory to your PATH,
then run `nupm --version`.

**2. From source checkout**

```bash
python novium-upm.py <command>
# or
pip install -e .
```

**3. Shell wrappers** (`bin/`)
- **PowerShell**: `bin/nupm.ps1`
- **Windows CMD**: `bin/nupm.cmd`
- **Bash / POSIX**: `bin/nupm`

You need Python 3.10+ on PATH to run NUPM; the launchers and installers locate it
automatically.

To add `nupm` to your PATH in PowerShell:
```powershell
$env:PATH = "C:\Users\uchih\Novium software stack\Novium Universal Package Manager\bin;" + $env:PATH
```

### Basic Commands

```powershell
# Initialize a new package
nupm init my_ai_app --kind lang

# Add a Novium language library
nupm add std-math@^1.0.0

# Add a native C ABI library (Runtime)
nupm add cabi:libnovium_runtime@1.0.0

# Add an AI Model checkpoint (Gemma 2B)
nupm add model:gemma-2b-health-edge@2.6.0

# Add a RAG medical dataset
nupm add dataset:novium-rag-medical@1.0.0

# Add an MCP agent skill
nupm add skill:hermes-agent-skills@1.2.0

# Install & synchronize all dependencies
nupm install

# Update dependencies to latest compatible versions
nupm update

# List installed packages
nupm list

# Display dependency tree
nupm tree

# Explain why a package is in dependencies
nupm why std-core

# Verify package integrity against lockfile
nupm verify

# Show detailed info for a package
nupm info cabi:libnovium_runtime

# Clean local packages or caches
nupm clean
nupm clean --all

# Package into a redistributable .nupkg
nupm pack

# Inspect and audit the entire Novium workspace
nupm workspace audit
nupm workspace sync

# Diagnostics & project hygiene
nupm outdated            # newer versions matching each requirement
nupm audit               # manifest + lockfile coherence + advisory scan
nupm doctor              # cache root, registry reachability, toolchains, workspace
nupm manifest            # validate (and --json print) this folder's novium.json
nupm cache verify        # re-hash every cached package, report corruption
nupm cache gc            # prune unreferenced objects (--dry-run to preview)
nupm harden              # security & consistency gate (manifest, lockfile, commands, cache)

# Universal Stress Framework bridge (runs Novium Test framework/)
nupm stress --tier quick          # this folder's suite (from ecosystem.stress.suite)
nupm t                            # tiny alias for the same thing
```

### Tiny Commands (memorize these)

Every member folder also carries a `nupm.py` shim, so from **any** project
directory you can use the same 5 one-letter commands — no flags, no typing
build tool names. Each one **auto-syncs dependencies first** (installs/updates
when `novium.json` changed or the lockfile is stale) and `b`/`r` also
**self-update check** against the registry:

| Command | Full form    | What it does                                              |
| ------- | ------------ | --------------------------------------------------------- |
| `i`     | `install`    | Sync/resolve dependencies into `novium.lock.json`         |
| `b`     | `build`      | Auto-sync deps → build (CMake/Cargo/Go/Python detected)   |
| `r`     | `run`        | Auto-sync deps → build if needed → launch the app         |
| `t`     | `test`       | Run the declared test task, else the stress suite       |
| `up`    | `update`     | Bump deps to newest compatible versions                   |
| `h`     | `harden`     | v1.0 security & consistency gate (see §4.2)               |

And for NUPM itself:

| Command         | What it does                                            |
| --------------- | ------------------------------------------------------- |
| `nupm self-update` (alias `up-self`) | Reinstall NUPM when a newer release is in the registry |

```powershell
# From ANY member folder (Runtime, Emulator, RAG, UPM, ...):
python nupm.py i     # install deps
python nupm.py b     # build this project
python nupm.py r     # run this project
python nupm.py t     # test this project
python nupm.py up    # update deps
python nupm.py h     # harden (security gate)

# Or via the global `nupm` on PATH — identical behavior:
nupm b ; nupm r ; nupm t ; nupm up ; nupm i ; nupm h
nupm self-update
```

`b` and `r` read `ecosystem.nupm.build` / `ecosystem.nupm.run` from
`novium.json` first, then fall back to detecting `CMakeLists.txt`,
`Cargo.toml`, `go.mod`, `pyproject.toml` or `*.nvm` files. The lockfile is
stamped with a manifest fingerprint so a stale `novium.json` automatically
triggers `install` before the build/run — no manual sync ever needed.

### 4.1 Full Command Reference (v1.0, 43 commands)

> See [`docs/COMMANDS.md`](docs/COMMANDS.md) for the exhaustive, per-command
> reference (every option, argument and exit code).

| Tiny | Full | Category | Purpose |
| --- | --- | --- | --- |
| `i` | `install`, `sync` | deps | resolve + install all declared dependencies, write `novium.lock.json` |
| `up` | `update`, `upgrade` | deps | bump dependencies to newest compatible versions |
| — | `add <spec>`, `remove <spec>` | deps | edit a dependency (`[kind:]name[@version]`) and re-sync (`--editable` for local symlink) |
| `b` | `build` | build | auto-sync then build the current folder |
| `r` | `run` | build | auto-sync, build if needed, launch (`r -- <args>` forwards args) |
| `t` | `test`, `stress` | quality | run the declared `ecosystem.nupm.test` task, else `novium_stress` |
| — | `lint` | quality | run the declared `ecosystem.nupm.lint` task (`--software NAME` to target a member) |
| — | `ci`, `check` | quality | one-shot gate: sync→build→test→harden→lock→audit→sbom (`--json`) |
| `h` | `harden` | security | security & consistency gate (§4.2) |
| — | `self-update`, `up-self` | meta | upgrade NUPM itself from the registry |
| — | `completion <bash\|zsh\|powershell>` | meta | print a shell completion script |
| — | `init` | manifest | create a `novium.json` |
| — | `list`, `tree`, `why`, `info` | inspect | installed packages / dependency tree / provenance |
| — | `outdated [--workspace]`, `audit`, `verify`, `doctor` | inspect | staleness, coherence + advisories, checksums, toolchains |
| — | `manifest` | manifest | validate/print the manifest (`--json`) |
| — | `clean [--all] [--software NAME]` | inspect | remove `.novium` artifacts (and lockfiles with `--all`) |
| — | `pack`, `publish` | registry | build a `.nupkg`, publish to a local registry |
| — | `cache list\|clean\|verify\|objects\|gc\|export\|import` | registry | manage the global cache (+ content-addressed store stats/GC/portability) |
| — | `vendor [--out DIR] [--dry-run] [--offline] [--json]` | registry | materialize locked tree into `./vendor` for air-gapped/audited builds (`cargo vendor` style) |
| — | `sbom [--diff A B]`, `licenses` | supply chain | CycloneDX 1.5 / SPDX 2.3 SBOM (+diff) and license policy inventory (§4.7) |
| — | `workspace status\|audit\|sync\|build\|graph` | workspace | orchestrate the whole monorepo (+ targeted build & graph) |
| — | `serve` | registry | run the embedded HTTP registry |
| — | `export-c-deps` | build | regenerate `.novium-cdeps.json` for the C/C++ toolchain |
| — | `fetch` (alias `download`) | download | fetch files from file/http(s) URLs with checksum + resume (§4.9) |
| — | `index pypi\|crates <name>` | download | query an upstream ecosystem index and translate its metadata (§4.9) |

### 4.2 Self-Sync, Self-Update & Hardening (v1.0 mechanisms)

**Auto-sync (`b` / `r`).** Before building or running, NUPM compares
`novium.json` against `novium.lock.json` using two signals — mtime and a
sha256 manifest fingerprint (`manifestFingerprint`) stored inside the
lockfile. If the lockfile is missing, older than the manifest, or its
fingerprint no longer matches, `install` runs automatically and the lockfile
is re-stamped. Stamps are written **atomically** (temp file + `replace`) so a
crash can never leave a half-written lockfile.

**Self-update.** `b`, `r` and `self-update` consult the configured registry
(`--registry`, `$NOVIUM_REGISTRY`, or `~/.novium/local-registry`). A release
is only trusted if it passes `usable_release()`: the version string must be
well-formed (`1.2.3`, `v1.2.3-rc.1`) and the registry entry must carry a
non-empty `sha256`. Unsigned or malformed entries are silently ignored.
Applying an update reinstalls the manager source (`pip install -e .`).

**Environment knobs:**

| Variable | Effect |
| --- | --- |
| `NOVIUM_REGISTRY` | default registry URL/path for install + self-update |
| `NOVIUM_NO_SELF_UPDATE=1` | silence the "update available" notice on `b`/`r` |
| `NOVIUM_OFFLINE=1` | never contact any registry from `b`/`r`/`self-update` |
| `NOVIUM_JOBS` | default parallel fetch workers (default: 8) |
| `NOVIUM_REQUIRE_SIGNATURE=1` | fail-closed on unsigned registries by default |
| `NOVIUM_PUBLISHER_KEY` | default Ed25519 publisher public key (base64) |
| `NOVIUM_ALLOW_SOURCE` | allow building from source when no binary matches (default: true) |
| `NOVIUM_CMD_TIMEOUT` | seconds before a declared build/run command is killed (default 600, clamped 10–86400) |
| `NOVIUM_CACHE_DIR` / `NOVIUM_PKG_CACHE` | override the global package cache root |
| `NOVIUM_MAX_DOWNLOAD_BYTES` | per-file size cap for `nupm fetch` and handler downloads |
| `NOVIUM_GRACEFUL=1` | on transient fetch/build failures, skip the offending package and keep running (patch window) |
| `NOVIUM_LIBC` | force the Linux libc tag reported by `host_platform()` (`glibc`/`musl`) |
| `NOVIUM_PYPI_URL` / `NOVIUM_CRATES_URL` | override the upstream index base for `nupm index` |

#### Config file (`nupm.conf`)
All env vars above can also be set in a TOML config file, looked up in this order
(later overrides earlier):
1. ``$NOVIUM_CONFIG`` (explicit path)
2. ``./nupm.conf`` (project-local)
3. ``~/.config/nupm/nupm.conf`` (XDG)
4. ``~/.novium/nupm.conf`` (legacy)

CLI flags override env vars, which override the config file, which overrides
built-in defaults.

```toml
# ./nupm.conf
registry = "http://internal.registry.example"
jobs = 16
graceful = true
require_signature = true
publisher_key = "base64-encoded-ed25519-public-key"
```

#### Auto-updating dependencies (`nupm update`)

`nupm update` without a package spec checks the registry for newer versions of
every locked package and bumps them according to the `--bump` level:

| Flag | Meaning |
|---|---|
| `--bump patch` | Only same major.minor, higher patch (`1.2.3` → `1.2.4`) |
| `--bump minor` | Only same major, higher minor (`1.2.3` → `1.3.0`, default) |
| `--bump major` | Any higher major (`1.2.3` → `2.0.0`) |
| `--all` | Update every workspace member |
| `--dry-run` | Show what would change without writing |
| `--json` | Machine-readable output |

```powershell
nupm update                          # bump all deps (minor level)
nupm update --bump major             # allow major version bumps
nupm update --all                    # update every workspace member
nupm update --dry-run --json         # preview updates as JSON
nupm update libcore@^2.0.0           # update a specific package
```

Auto-update respects `--no-source`, `--jobs`, `--offline`, `--require-signature`,
and `--publisher-key` just like `nupm install`.

#### Concurrency safety

All `nupm` operations acquire a global advisory lock (`.novium-operation.lock`
in the cache root) before mutating the cache or any project store. This means:

- Multiple `nupm` processes for different projects run serially, not
  concurrently corrupting the shared cache.
- CI matrix jobs, background auto-update daemons, and interactive `nupm`
  invocations can safely overlap.
- Parallel downloads within a single install still use `jobs` workers
  (HTTP Range requests), so I/O is concurrent even though the lock serializes
  state changes.

```powershell
# Safe to run in parallel across projects/CI jobs:
nupm i          # project A
nupm i          # project B (waits on global lock, then proceeds)
```

#### Background auto-update daemon

For continuous dependency freshness, run `nupm update` on a schedule (cron,
Task Scheduler, or your CI runner). Combine with `--dry-run --json` to preview,
then apply:

```powershell
# Daily auto-update preview
nupm update --dry-run --json | ConvertFrom-Json

# Apply when satisfied
nupm update --all
```

#### Background jobs (`nupm update --background`, `nupm job`)

Long-running operations can be queued in the background so the terminal
returns immediately. Job state persists under the cache root (`<cache>/jobs/`),
so status survives process restarts.

```powershell
# Queue an update in the background — returns a job id immediately
nupm update --background
nupm update --background --bump major
nupm install --background
nupm sync --background

# Check job status
nupm job list                           # all jobs
nupm job status <id>                    # one job's status + result
nupm job status <id> --json             # machine-readable
nupm job cancel <id>                    # cancel a queued job
```

A background job runs through the normal install/update pipeline (resolve →
fetch → install → lock) on a worker thread. The global operation lock ensures
background jobs don't conflict with foreground `nupm` invocations.

#### Resolution cache

When you run `nupm i` / `nupm b` / `nupm r` and nothing has changed (same
manifest fingerprint, same registry content), NUPM skips resolution entirely
and reuses the cached plan from `.novium/resolution-cache/`. This makes
repeated builds effectively instant.

```powershell
# First run: resolves and caches the plan
nupm i

# Second run: cache hit, skips resolution
nupm i
```

The cache is invalidated automatically when the manifest changes or the
registry index content changes. It's also skipped for `--dry-run`, `--frozen`,
and `--offline` modes.

### 4.3 The Four Pillars (v1.0)

NUPM v1.0 closes the four gaps that separate a toy installer from a
production-grade distribution system. Each mechanism is documented with its
rationale and evidence in [`docs/GAP_ANALYSIS.md`](docs/GAP_ANALYSIS.md).

**Pillar 1 — Dependency resolution (backtracking solver).** `nupm/solver.py`
performs depth-first search over candidate versions with chronological
backtracking, and is invoked through the unchanged `DependencyResolver.resolve`
API. It still prefers the newest satisfying version (so previous resolutions are
unchanged), but when a deeper requirement conflicts it rewinds to an earlier
decision instead of failing. Genuinely unsatisfiable graphs raise a
human-readable error naming the conflicting package and the requirements
involved.

```powershell
nupm install        # resolves via the backtracking solver
```

**Pillar 2 — Deterministic lockfiles.** `novium.lock.json` now carries a
`contentHash` computed over the resolved pins only (no timestamp), plus
`platform`, `arch` and `python` host markers. Two installs of an unchanged
project therefore produce identical *pins* and an identical content hash, and a
hand-edited lockfile is detected. Output is **deterministic by default** — no
wall-clock `generatedAt` is written, so identical pins serialise to
byte-identical files (opt into a stamp with `NOVIUM_LOCK_TIMESTAMP=1`). The
schema is now `lockfileVersion: 2`; v1 files still load.

```powershell
nupm lock show      # platform, arch, python, content hash
nupm lock hash      # print just the reproducibility hash
nupm lock verify    # recompute contentHash + checksum coherence (exit 1 on drift)
```

**Pillar 3 — Environment isolation.** `nupm env create` reads the lockfile and
the C-ABI link map and materializes `.novium/env/`:

- `env.json` — a machine-readable descriptor (host identity, env-var sets,
  path prepends, package stores, optional venv path);
- `activate.ps1`, `activate.sh`, `activate.cmd` — activation scripts that
  prepend the project's `bin`/`Scripts`, `PYTHONPATH`, and library dirs and set
  the `NOVIUM_*` variables;
- `--venv` — a real Python virtual environment created with the running
  interpreter's `venv` module.

`nupm/env.py` also exposes `apply_to_environ()`, so future `nupm run` /
embedded runners can execute inside the isolated environment without a shell.

```powershell
nupm env create --venv     # materialize env + virtualenv + activation scripts
nupm env show              # print the descriptor
nupm env activate          # print activation instructions
nupm env clean             # remove the environment
```

**Pillar 4 — Binary & source distribution.** `nupm/platform_tag.py` computes the
host triple and wheel-style tags (`win_amd64`, `manylinux_2_17_x86_64`,
`macosx_11_0_arm64`, …). Registry entries may advertise an `artifacts` list; the
installer ranks them (exact platform binary > universal wheel > source archive)
and downloads the best match for this host. When no prebuilt artifact fits and
`--source` is enabled (the default), the sdist is fetched and compiled with the
local toolchain. Fetches run in parallel.

```powershell
nupm install --no-source   # refuse to build; fail loudly if no binary matches
nupm install --jobs 16     # more parallel download workers
```

**Foundation guarantees (conformance-tested).** The pillars share a single
source of truth, `nupm.cache.LOCAL_STORE_DIRS` — handlers, `nupm env` and
`nupm verify` all resolve stores through `local_store_dir(...)`, so an isolated
environment can never point at the wrong package directory. `VersionConstraint`
supports conjunction (`&&`/`,`), disjunction (`||`) and negation (`!=`) for real
dependency graphs. These invariants, plus the pillar→module→invariant contract
in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), are enforced by
`tests/test_pillars.py`.

### 4.4 Infrastructure as Code

The dev/CI environment is defined declaratively — no bespoke scripts:

- **`Dockerfile`** — a Python 3.13 image with the native toolchains (`cmake`,
  `ninja`, `build-essential`) needed for source builds; installs NUPM editable.
- **`docker-compose.yml`** — `upm` (tests), `ci` (tests + harden + lock verify),
  and `registry` (embedded HTTP registry) services. Verify with
  `docker compose config --quiet`.
- **`pixi.toml`** — cross-platform environment + task definitions (`pixi run
  lint` / `type` / `coverage` / `ci`, plus `test`, `harden`, `lock-verify`).
- **`.github/workflows/ci.yml`** — GitHub Actions CI: lint + type-check, a
  test matrix (Linux + Windows × Python 3.10–3.13) with coverage, the
  hardening gate, lockfile integrity, and `docker compose config`.
- **`.pre-commit-config.yaml`** — `pre-commit install` runs the **same gates
  locally** (ruff, mypy, lockfile integrity on commit; hardening gate + unit
  suite on push). All hooks are `language: system` local hooks, so they reuse
  the `dev` extra's tools and mirror CI exactly (no separate hook environments).

The IaC is **machine-validated without the `pixi` binary**: `nupm h` (and
`tests/test_iac.py`) parse `pixi.toml`/`pyproject.toml` (TOML) and
`docker-compose.yml` (YAML) in-tree, asserting the required structure (project
name, non-empty string tasks, a `services` map, a `FROM` instruction, a valid
local-hook pre-commit config) and that the `pixi.toml` and `pyproject.toml`
versions stay in lockstep. `docker compose config` remains the authoritative
Docker check in CI.

```powershell
docker compose config --quiet          # verify the compose file parses
docker compose run --rm upm            # run the unit suite in-container
docker compose run --rm ci             # tests + harden + lock verify
docker compose up registry             # serve the sample registry on :8900
pixi run test                          # same suite via pixi (where pixi is installed)
```

### 4.5 Supply-Chain Signing (Ed25519)

Registries can be cryptographically signed and consumers can *require* it.
Signing is an optional extra (`pip install "nupm[signing]"`); without the
`cryptography` package the installer degrades cleanly to checksum-only mode.

- **Signed index** — a publisher signs `registry.json`; the signature covers a
  canonical JSON serialization of every package's `sha256`, so the whole catalog
  is tamper-evident. `require_signature` **fails closed**: an unsigned or
  invalid index aborts the operation (it is never silently degraded to the
  cache).
- **Defense-in-depth package signatures** — when a package entry also carries a
  `signature`, the downloaded archive's bytes are verified against it (on top of
  the checksum that the signed index already authenticates).
- **TOFU trust store** — the first key seen for a publisher is pinned; a later
  key change for the same publisher is **refused** (key-rotation detection)
  unless you explicitly `nupm trust add`. Pin a publisher out-of-band with
  `--publisher-key` for zero-trust. When a publisher legitimately rotates its
  key, `nupm trust rotate <publisher> <new-public-key>` updates the pin
  explicitly — it refuses to *establish* a pin for an unknown publisher, so
  rotation can never silently bootstrap trust.

Verify the signature failure is fatal, not advisory — a tampered index or a
swapped publisher key exits non-zero even when the fallback cache is warm.

```powershell
nupm keygen --out .keys                          # -> novium-signing.key / .pub
nupm publish ./pkg --registry ./reg --key .keys/novium-signing.key --publisher acme
nupm sign-index --registry-dir ./reg --key .keys/novium-signing.key --publisher acme
nupm trust add acme <base64-public-key>          # pin a publisher
nupm trust list                                  # show pinned publishers
nupm trust rotate acme <new-base64-key>          # explicit key rotation
nupm install --require-signature                 # refuse unsigned/untrusted registries
nupm install --require-signature --publisher-key <b64>   # zero-trust pin
```

### 4.6 Search, plan preview & isolated runs

- **`nupm search [query] [--kind K] [--json]`** — queries the configured
  registry index(es) and lists matching packages (name, kind, newest version,
  all versions, description/tags). `--json` emits a stable machine-readable
  shape for scripting.
- **`nupm install|sync|update|remove|add --dry-run [--json]`** — resolves the
  full plan (including the host-selected artifact per package) and prints it
  *without* writing a lockfile, mutating the manifest, downloading, or
  installing anything. `--json` emits the plan as JSON (`--dry-run --json`).
- **`nupm r` / `nupm run`** — when a project has a materialized
  `.novium/env` (`nupm env create`) the app runs **inside that isolated
  environment** (its `PATH`/`PYTHONPATH`/`NOVIUM_*` overlays applied to the
  subprocess). Disable with `--no-env`.
- **Transactional `nupm add`** — the dependency is recorded on an in-memory
  manifest, then resolved and installed; `novium.json` (and the lockfile) are
  written **only after** success. A failed `add` (unknown package, unsatisfiable
  version, signature failure) leaves the manifest byte-for-byte unchanged.
- **`nupm b|r|t|test|stress|clean|lint --software <member>`** — build, run,
  test, clean or lint **any** workspace member from one place instead of
  `cd`-ing into it. The member is resolved by key (`test-framework`), folder
  name (`Novium Test framework`) or path; `t`/`test`/`stress` prefer the
  member's declared `ecosystem.nupm.test`/`stress` task, `clean`/`lint` run its
  declared `ecosystem.nupm.clean`/`lint` task. Extra args pass through after
  `--`. A `nupm` shim is placed on `PATH` first, so member commands that shell
  out to `nupm` (e.g. `nupm workspace build`) also work from a source checkout.
- **`nupm ci` / `nupm check`** — the one-shot gate: `sync → build → test →
  harden → lock → audit → sbom`, printing a `[PASS]/[FAIL]/[SKIP]` line per
  stage and exiting non-zero if any stage fails. Every stage is individually
  skippable (`--no-build`, `--no-test`, `--no-harden`, `--no-audit`,
  `--no-sbom`, `--no-workspace`) and `--json` emits
  `{"ok": …, "stages": [...]}` for CI.
- **`nupm env run -- <cmd>`** — execute any command with the project's isolated
  environment applied (deriving one on the fly when `.novium/env` is absent).
- **`nupm completion bash|zsh|powershell`** — print a shell completion script to
  redirect into your shell's completion directory.

```powershell
nupm search gemma --kind model
nupm search --json | ConvertFrom-Json
nupm install --dry-run --json          # inspect the plan, change nothing
nupm r                                 # uses .novium/env when present
nupm r --no-env -- --port 9000         # run against the ambient environment
nupm b --software test-framework       # build a top-folder member by name
nupm run --software test-framework -- -d "target"
nupm lint --software language          # run a member's declared lint task
nupm ci --json                         # one-shot gate, machine-readable
nupm env run -- python -c "import sys; print(sys.prefix)"
nupm completion powershell > nupm.ps1
```

### 4.7 SBOM, licenses & content-addressed storage

- **`nupm sbom [--path .] [--out FILE] [--format cyclonedx|spdx] [--workspace] [--timestamp]`** — emits an
  SBOM derived from the deterministic lockfile: one component/package
  per pinned package (with SHA-256 hash, `pkg:novium/...` purl, kind/source
  properties and declared license) plus a dependency graph. `--format spdx`
  emits an **SPDX 2.3** document instead of the default **CycloneDX 1.5**, and
  `--workspace` aggregates every workspace member into a single document
  (members linked from the workspace root, dependencies merged and de-duplicated).
  Output is **byte-reproducible** — the serial/nonce is a deterministic hash of
  the pins, not a random UUID — so the SBOM is safe to commit and diff;
  `--timestamp` opts into a wall-clock stamp.
- **`nupm sbom --diff A B [--json]`** — compare two SBOM sources (a project
  directory, a lockfile, or an emitted SBOM file) and report `added`/`removed`/
  `changed` components; exits non-zero on any difference, so a PR can fail when
  the dependency surface drifts.
- **`nupm licenses [--json] [--strict] [--allow A,B] [--deny X,Y]`** — a license
  inventory for the project and every locked dependency; undeclared licenses are
  reported as `UNKNOWN`, and `--strict` exits non-zero when any are found
  (CI-friendly). `--deny` fails on any listed license and `--allow` restricts to a
  whitelist (anything else, including `UNKNOWN`, fails) — a policy gate for CI.
  A **versioned policy** may be committed as `.novium/policy.json` or a
  `policy.licenses` object in `novium.json` (`{"licenses": {"allow": [...],
  "deny": [...], "strict": true}}`); it is merged with the CLI flags (CLI wins).
- **Content-addressed store** — extracted package trees are stored **once**
  under their content hash (`<cache>/objects/sha256/<aa>/<hash>`) and
  **hardlinked** into each project store (byte-copy fallback across volumes),
  so N projects sharing a dependency occupy one copy on disk. `nupm cache
  objects` shows object count + size; `nupm cache verify` re-hashes both
  the package tree (`contentHash`) and every object; `nupm cache gc [--dry-run]`
  mark-and-sweep prunes unreferenced objects and incomplete temp fetches.
- **Portable cache** — `nupm cache export --out cache.tar.gz` writes a portable
  gzip tar of the package + object stores (share a warm cache with a teammate or
  pre-seed a CI runner); `nupm cache import FILE` merges it back in, confined to
  the package/object stores (any member that would escape the cache is rejected).

```powershell
nupm sbom --out build/sbom.json          # CycloneDX 1.5, reproducible
nupm sbom --format spdx                   # SPDX 2.3 document
nupm sbom --workspace --out ws.spdx.json  # one document for the whole workspace
nupm sbom --diff HEAD~1 HEAD --json       # fail CI when the dependency surface drifts
nupm licenses --allow MIT,Apache-2.0      # fail CI on any other license
nupm outdated --workspace                 # survey every member for staleness
nupm cache objects                         # dedup stats (hardlink-shared)
nupm cache verify                          # re-hash stores + objects
nupm cache gc --dry-run                    # show what GC would reclaim
nupm cache export --out cache.tar.gz       # portable warm cache
nupm cache import cache.tar.gz             # merge it into the local cache
```

### 4.8 Hermetic installs & vulnerability audit

- **`nupm install --frozen`** — install **verbatim from the lockfile** with no
  re-resolution: the lockfile is the single source of truth for versions,
  sources and checksums. It refuses to run when the manifest has drifted from
  the lock (fingerprint/contentHash mismatch, or a declared dependency missing
  from the lock), telling you to re-run `nupm i` first.
- **`--offline`** — never touch the network. The registry index and all fetches
  are skipped; only the local cache is consulted, and an install fails loudly if
  a required artifact is not already cached. `--frozen --offline` together give a
  fully hermetic, reproducible install. Both also honour the `NOVIUM_FROZEN` /
  `NOVIUM_OFFLINE` environment variables (`1`/`true`/`yes`).
- **`nupm audit [--advisories FILE] [--no-vuln] [--json]`** — extends the
  manifest/lockfile audit with an **OSV-inspired advisory scan** of every locked
  package. It ships a small bundled advisory set so it works with **no network**;
  extra/override records load from `--advisories FILE` or the `NOVIUM_ADVISORIES`
  environment variable. Findings include the advisory id, severity, affected
  range and fixed version, and make the command exit non-zero.

```powershell
nupm i --frozen --offline                 # install exactly what is locked, no network
NOVIUM_ADVISORIES=advisories.json nupm audit
nupm audit --json                          # machine-readable findings
```

### 4.9 Generic downloader & the C/C++ backend

**`nupm fetch <url>...`** (alias `download`) is the low-level file fetch at the
heart of every ecosystem handler, promoted to a first-class command so NUPM can
also act as a plain, cross-platform downloader:

- Reads `file://`, `http://` and `https://` sources (bare local paths and
  Windows drive paths are accepted too).
- One URL → `-o` is the destination file; many URLs → `-o` is a directory and
  downloads run in parallel (`--jobs`).
- `--checksum`/`--sha256`/`--algo` verify the digest **before** publishing the
  destination (atomic `os.replace`), so a mismatch fails closed and leaves
  nothing behind.
- Resumes a partial `<dest>.part` via an HTTP `Range` request (`--no-resume` to
  disable). Resume is guarded by the server's `ETag`/`Last-Modified` (replayed
  as `If-Range`, stored in a `<dest>.part.meta` sidecar), so a changed remote
  object is re-fetched rather than spliced. Transient failures (`5xx`, network)
  retry with backoff; non-retryable `4xx` statuses fail fast; the per-file size
  cap is enforced. `--stdout` streams a single URL (combined with
  `--checksum`/`--sha256` it spools to a temp file, then verifies **before**
  emitting, so no unverified bytes are ever written); `--json` reports results.

```powershell
nupm fetch https://example.com/tool.tar.gz -o tool.tar.gz --sha256 <hex>
nupm fetch https://a/f.whl https://b/g.whl -o dist/ --jobs 4
```

**C/C++ backend (`nupm/cpp.py`).** The `cabi` handler now discovers a package's
layout (`include/`, `lib/`, headers-only), normalises link names across
`.so`/`.dylib`/`.dll`/`.a`/`.lib`, and writes `pkg-config` files. `.novium-cdeps.json`
records the discovered `pkgconfig_dirs` (`schema_version` `1.1`), so C/C++
consumers get correct include/library paths on every OS. Cross-platform host
detection (`nupm/platform_tag.py`) also reports the Linux libc (glibc/musl) and
the running macOS version, and expands the manylinux/musllinux/macosx tag matrix.

**Upstream ecosystem indexes (`nupm/indexes.py`).** NUPM can also speak directly
to Python and Rust package indexes: `PyPIIndex` (PyPI JSON API) and `CratesIndex`
(crates.io API) translate an upstream release into a NUPM registry entry —
kind, source URL, sha256, dependencies, and a platform-tagged `artifacts` list
for wheels — so the same resolver and artifact selection handle CPython wheels
and crates. Requirements are best-effort mapped to NUPM constraint syntax
(`~=`→`~`, `===`→`==`), cargo bare/`.*` versions follow cargo's caret/wildcard
semantics, and PEP 508 environment markers are evaluated against the running
host so foreign-platform and `extra == ...` dependencies are dropped. Query
them with `nupm index`:

```powershell
nupm index pypi requests --version 2.31.0 --json
nupm index crates serde            # latest release + normal dependencies
nupm index pypi numpy --all        # every published version
```

Mirrors / offline caches are supported via `NOVIUM_PYPI_URL` and
`NOVIUM_CRATES_URL`. Registry index and archive fetches also delegate to the
shared downloader transport (`nupm.downloader.read_bytes`), so the same
size-cap, retry and HTTP-status policy applies everywhere.

---

## 4.10 Resilience, Performance & Dev Workflow

**Fast-path install.** When you run `nupm i` (no `package-spec`) and the
lockfile's `manifestFingerprint` matches the current manifest and every locked
package is already in the cache, NUPM skips resolution entirely and just re-stamps
the lockfile. This makes `b`/`r`/`t` effectively no-ops when nothing changed.

**Graceful degradation (`NOVIUM_GRACEFUL=1`).** During a patch window or flaky
network, transient fetch/build/store failures skip the offending package and
keep installing instead of aborting. Resolution failures (unknown package) still
fail fast.

```powershell
NOVIUM_GRACEFUL=1 nupm i        # skip broken artifacts, keep going
```

**Editable installs (`nupm add --editable <path>`).** Symlink (or copy on
cross-volume) a local directory into `.novium/packages/<name>/0.0.0/` instead of
downloading. Records `editable: true` in the lockfile so the Novium runtime team
can iterate on local C++/Rust code without a publish step.

```powershell
nupm add --editable ./libnovium_runtime
```

**Vendor (`nupm vendor [--out DIR]`).** Materialize the entire locked dependency
tree into `./vendor/<kind>/<name>/<version>/` for air-gapped or audited builds
(`cargo vendor` / `pip download` style). Supports `--dry-run`, `--offline`, `--json`.

```powershell
nupm vendor --out ./vendor          # air-gap ready
nupm vendor --dry-run               # preview, no writes
nupm vendor --json                  # machine-readable manifest
```

**Launcher (`bin/nupm-launcher`).** Single entrypoint like Python's `py` launcher
— finds a Python interpreter (`python3`, `python`, `py`) and execs
`novium-upm.py`. Use it when you want one `nupm` command that works regardless of
which Python is on PATH.

```powershell
bin\nupm-launcher.cmd --version     # Windows
./bin/nupm-launcher --version       # POSIX
```

**Parallel downloads.** Large archives (≥ 4 MiB) are fetched over HTTP `Range`
requests split across concurrent workers, then reassembled in order with checksum
verification. Small files and servers without `Accept-Ranges` fall back to
single-stream automatically.

---

## 5. Universal Manifest (`novium.json`) Specification

```json
{
  "name": "my_novium_application",
  "version": "1.0.0",
  "edition": "2024",
  "kind": "lang",
  "description": "Multi-tier Novium application combining C ABI runtime, local AI model, and language code",
  "license": "MIT",
  "dependencies": {
    "std-math": "^1.0.0"
  },
  "c_dependencies": [
    {
      "name": "libnovium_runtime",
      "version": "^1.0.0",
      "include": "include",
      "library": "build/libnovium_runtime.dll",
      "symbols": ["novium_runtime_init", "novium_eval_bytecode", "novium_alloc"]
    }
  ],
  "model_dependencies": [
    {
      "name": "gemma-2b-health-edge",
      "version": "2.6.0",
      "format": "gguf",
      "quantization": "q4_k_m",
      "ctx_len": 4096
    }
  ],
  "dataset_dependencies": [
    {
      "name": "novium-rag-medical",
      "version": "1.0.0",
      "dim": 768,
      "chunks": 25000
    }
  ],
  "build": {
    "target": "native",
    "profile": "release"
  }
}
```

---

## 6. Compiler Link Integration (`.novium-cdeps.json`)

When `nupm install` installs native C ABI dependencies, it automatically generates `.novium-cdeps.json` at the project root. The Novium compiler (`novium.exe`) and build systems read this file directly to configure include directories, linker flags, and dynamic library search paths:

```json
{
  "schema_version": "1.0",
  "managed_by": "novium-upm",
  "include_dirs": [
    "C:/Users/uchih/Novium software stack/Novium Runtime/include",
    "C:/Users/uchih/Novium software stack/Novium Emulator/include"
  ],
  "library_dirs": [
    "C:/Users/uchih/Novium software stack/Novium Runtime/build",
    "C:/Users/uchih/Novium software stack/Novium Emulator/build"
  ],
  "libraries": [
    "novium_runtime",
    "aism_emulator"
  ],
  "c_flags": [],
  "required_symbols": [
    "novium_runtime_init",
    "novium_eval_bytecode"
  ]
}
```

---

## 7. C ABI Direct Runtime Bridge

NUPM provides `include/novium_pkg_abi.h`, allowing C++20 `libnovium_runtime` and foreign applications to call the Universal Package Manager without shelling out:

```c
#include "novium_pkg_abi.h"

int main() {
    // Install a package programmatically
    int rc = novium_pkg_install("cabi:libnovium_runtime", "^1.0.0", ".");
    if (rc == NOVIUM_PKG_OK) {
        printf("Package installed successfully.\n");
    }

    // Query installed packages
    char buffer[4096];
    novium_pkg_list(buffer, sizeof(buffer));
    printf("Installed: %s\n", buffer);
    return 0;
}
```

---

## 8. Workspace Orchestration & Auditing

NUPM includes built-in workspace commands to manage the entire monorepo:

### `nupm workspace audit`
Scans all 10+ sub-projects and validates:
- Workspace manifest conformance against `novium.workspace.json`
- README version pins vs. manifest declarations
- C ABI header availability (`novium_runtime_abi.h`, `aism.h`)
- Missing members or broken paths

### `nupm workspace sync`
Cross-links runtime headers and compiled emulator/runtime DLLs to the compiler and web layers, refreshing `.novium-cdeps.json`.

### `nupm workspace build [--profile release] [member] [--members A,B]`
Builds the entire stack in dependency (topological) order — or just a subset with
its prerequisite closure when a `member` or `--members A,B` is given. Returns
non-zero if any member fails.

### `nupm workspace graph [--format dot|mermaid|json]`
Renders the member dependency graph (derived from each member's declared
dependencies) as Graphviz `dot`, a Mermaid diagram, or JSON.

---

## 9. Security Architecture (hardened in v1.0)

1. **ZipSlip Defense**: All package archives are validated during in-memory decompression. Paths attempting to escape the target extraction root via directory traversal (`../`, absolute paths, drive letters) trigger a fatal `SecurityError`.
2. **Cryptographic Checksums**: Every download and lockfile entry validates against a mandatory `sha256` hash.
3. **Symlink Restrictions**: Archive members declaring symlinks or device files are rejected to prevent local privilege escalation.
4. **Atomic Writes**: Lockfiles and manifests are written via temporary files and replaced atomically, preventing corruption during abrupt process termination (the smart fingerprint stamp follows the same temp-file + `replace` protocol).
5. **Command Guards (`b`/`r`)**: manifest-declared commands are rejected if they contain NUL bytes, embedded newlines, or exceed 4096 chars; every declared command runs under a wall-clock timeout (`NOVIUM_CMD_TIMEOUT`, default 600 s) and a non-zero exit is propagated.
6. **Argument Quoting**: runtime arguments forwarded by `nupm r -- <args>` are quoted per-OS (`list2cmdline`-style on Windows, `shlex.quote` on POSIX) and args containing NUL/newline are refused — so `nupm r -- "& del ..."` cannot inject into the declared run command.
7. **Executable Confinement**: when `r` auto-launches a CMake artifact, the chosen `.exe` must *resolve* inside the project's `build/` directory (blocks planted symlinks pointing outside).
8. **Profile Validation**: `--profile` is restricted to `release|debug` before reaching any build tool.
9. **Release Trust**: self-update only considers registry releases whose version parses as semver *and* whose entry carries a `sha256` (`usable_release()`); `NOVIUM_OFFLINE=1` disables all registry contact.
10. **Registry Scheme Allow-list**: `nupm harden` rejects registry URLs whose scheme is not `http/https/file` (plain local paths and Windows drive paths remain valid).
11. **Hardening Gate**: `nupm h` (alias `harden`) runs all of the above statically over a folder — manifest schema, lockfile checksums + fingerprint freshness, command audit (NUL/newline/length + deny-listed payloads such as `curl | sh`, `irm | iex`, fork bombs), global cache corruption, workspace contract findings — and exits non-zero on any CRITICAL/HIGH finding. Use it as the CI quality gate: `nupm h --path .` (add `--no-workspace` to skip monorepo findings).
12. **IaC Validation**: when the folder declares Infrastructure as Code, `nupm h` parses `pixi.toml`/`pyproject.toml` (TOML) and `docker-compose.yml` (YAML) in-tree and asserts their structure (project name, string tasks, a `services` map, a `FROM` instruction) — machine-checked even where `pixi`/`docker` are not installed.
13. **Supply-Chain Signing (v1.0)**: registry indexes and package archives may be Ed25519-signed. Under `--require-signature` an unsigned/invalid index is a **fatal** error (`RegistrySignatureError`) — it is never swallowed by the registry-unavailable fallback. A publisher's key is pinned on first use (TOFU) and a later key change is refused. Downloads are size-bounded and retried with backoff; cache and registry writes are advisory-locked and atomic.

---

## 10. Running Tests

NUPM v1.0 ships **403 unit tests** across thirty-one suites covering manifests,
security, SemVer + backtracking resolution, deterministic lockfiles, handlers,
CLI, workspace integration, the smart build/run engine, the hardening gate,
isolated environments, platform-tag artifact selection, the generic downloader
(resume/checksum/size-cap), the C/C++ package backend, upstream PyPI/crates.io
index clients, registry integrity,
supply-chain signing (incl. trust rotation), search/dry-run/isolated-run
features, transactional `add`, property-based (SemVer/constraint/solver)
invariants, end-to-end HTTP signing, SBOM/licenses (CycloneDX + SPDX, policies,
workspace aggregation), content-addressed storage + GC, hermetic
`--frozen`/`--offline` installs, the offline advisory audit, the pillar
conformance invariants, and Infrastructure-as-Code + pre-commit validation:

| Suite | File | Covers |
| --- | --- | --- |
| manifests | `tests/test_manifest.py` | roundtrip, SemVer parsing/comparison, version constraints |
| **semver** | `tests/test_semver.py` | strict SemVer-2.0.0 parsing, prerelease precedence, randomized comparison properties |
| security | `tests/test_security.py` | ZipSlip, path traversal, checksums, C ABI buffers |
| resolver | `tests/test_resolver.py` | single/transitive/circular dependency resolution |
| **solver** | `tests/test_solver.py` | backtracking, newest-preference, unsat explanation, cycle detection, diamonds |
| **lockfile** | `tests/test_lockfile.py` | timestamp-independent contentHash, tamper detection, host markers, `nupm lock` |
| **environment** | `tests/test_env.py` | `nupm env create/show/clean`, activation scripts, `apply_to_environ` |
| **platform** | `tests/test_platform.py` | host identity, libc/macOS detection, wheel-tag matrix, artifact ranking (binary > universal > sdist) |
| **downloader** | `tests/test_downloader.py` | `nupm fetch` (file/http, checksum atomicity, size caps, `Range`/`If-Range` resume, retries, `read_bytes`), `nupm download` CLI |
| **indexes** | `tests/test_indexes.py` | PyPI/crates.io translation, wheel-tag parsing, PEP 440/cargo constraint mapping, registry download delegation |
| **cpp** | `tests/test_cpp.py` | C/C++ layout discovery, link-name normalisation, `pkg-config` emit, `cabi` `.novium-cdeps.json` |
| **registry** | `tests/test_registry.py` | bounded downloads, retry/backoff, atomic locked index writes, embedded HTTP server |
| **signing** | `tests/test_signing.py` | keygen/verify roundtrip, tamper detection, fail-closed `--require-signature`, TOFU key-change rejection, `keygen`/`sign-index`/`trust` CLI |
| **features** | `tests/test_features.py` | `nupm search` (+`--json`), `--dry-run`/`--json` plan preview, isolated-env `nupm r`, single version source, `--frozen`/`--offline` |
| **properties** | `tests/test_properties.py` | hypothesis: SemVer parse/order laws, operator⇔`cmp` agreement, any solved plan is consistent + topologically ordered |
| **http-signing** | `tests/test_http_signing.py` | publish→sign→authenticate→download over the embedded HTTP registry, fail-closed unsigned/tampered/corrupt cases |
| **sbom** | `tests/test_sbom.py` | CycloneDX 1.5 + SPDX 2.3 shape, hashes/purl/licenses, dependency graph, byte-reproducibility, workspace aggregation, license policy |
| **cas** | `tests/test_cas.py` | content-addressed dedup, hardlink share-inode + copy fallback, tamper detection, `nupm cache objects`/`verify`/`gc` |
| **audit** | `tests/test_audit.py` | offline advisory scan, bundled + custom sources, malformed-source handling, `nupm audit`/`--json`/`--no-vuln` |
| **pillars** | `tests/test_pillars.py` | handler/store-map conformance, env exposes real stores, lockfile reproducibility, solver topological order, compound constraints |
| **iac** | `tests/test_iac.py` | pixi/pyproject TOML structure + version lockstep, compose services, Dockerfile `FROM`, pre-commit local-hook config, `nupm h` IaC findings |
| **workflows** | `tests/test_workflows.py` | `nupm ci`/`check` gate (+`--json`), per-member task dispatch & `--software` (lint/clean), versioned license policy, workspace graph + targeted build, `sbom --diff`, `cache export/import`, `env run`, shell completion |
| handlers | `tests/test_handlers.py` | post-install hooks for all 8 package domains |
| CLI | `tests/test_cli.py` | init/pack/tree/why/verify/clean flows |
| workspace | `tests/test_workspace.py` | workspace audit + sync |
| smart | `tests/test_smart.py` | auto-sync fingerprints, run-plan detection, `b`/`r`/`t`/`up`/`i` aliases, self-update versioning |
| hardening | `tests/test_hardening.py` | command guards, arg quoting, atomic stamps, profile validation, `nupm h` gate, release trust rules |

```powershell
python -m unittest discover -s tests -v
```

Output:
```
Ran 403 tests in ~41s

OK
```

CI recommendation: run the suite (with coverage), lint, type-check, the
deterministic-lockfile check, and the hardening gate. Locally, `pre-commit
install` wires the same gates into git (ruff + mypy + lock verify on commit;
hardening gate + unit suite on push). This is exactly what
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) does on every push/PR
(test matrix across Python 3.10–3.13 on Linux + Windows, plus
`docker compose config` and `pre-commit run --all-files`):

```powershell
python -m ruff check .                       # lint (config in pyproject.toml)
python -m mypy                               # static types (nupm package)
python -m coverage run -m unittest discover -s tests
python -m coverage report
python novium-upm.py lock verify             # contentHash + checksum coherence
python novium-upm.py h --path .              # fails on CRITICAL/HIGH findings
pre-commit run --all-files                   # the same gates, as git hooks
```
