# Novium Universal Package Manager (NUPM) v1.1

> **The unified package, dependency, and asset manager engineered for everything in the Novium Software Stack.**
>
> **Release:** Novium Universal Package Manager **v1.1** (`novium_upm` 1.1.0 / edition 2024)
> **Headline features in v1.1:**
> - **Backtracking solver** — dependency resolution is now a depth-first search with chronological backtracking, so satisfiable graphs the old greedy resolver rejected now resolve, with human-readable unsatisfiable explanations.
> - **Deterministic, self-verifying lockfiles** — a timestamp-independent `contentHash` plus `platform`/`arch`/`python` markers; `nupm lock verify` recomputes the hash and detects tampering.
> - **Isolated environments** — `nupm env create` materializes `.novium/env/` with an optional real Python venv and `activate.ps1` / `activate.sh` / `activate.cmd` activation scripts.
> - **Platform-aware binary & source distribution** — host-tag detection selects the right wheel/binary, and `--source` compiles a dependency from source when no prebuilt artifact fits the OS/CPU.
> - **Parallel fetch** — cache-miss archives are downloaded concurrently (`--jobs`).
>
> **Headline features retained from v1.0:**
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

## 4. Quickstart

### Installation & Shell Wrappers
NUPM comes with out-of-the-box launchers:
- **PowerShell**: `bin/nupm.ps1`
- **Windows CMD**: `bin/nupm.cmd`
- **Bash / POSIX**: `bin/nupm`
- **Python**: `python novium-upm.py <command>` or `pip install -e .`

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
nupm audit               # manifest + lockfile coherence for this project
nupm doctor              # cache root, registry reachability, toolchains, workspace
nupm manifest            # validate (and --json print) this folder's novium.json
nupm cache verify        # re-hash every cached package, report corruption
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
| `t`     | `test`       | Run this folder's stress suite (`--tier quick` default)   |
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

### 4.1 Full Command Reference (v1.0, 36 commands)

| Tiny | Full | Category | Purpose |
| --- | --- | --- | --- |
| `i` | `install`, `sync` | deps | resolve + install all declared dependencies, write `novium.lock.json` |
| `up` | `update`, `upgrade` | deps | bump dependencies to newest compatible versions |
| — | `add <spec>`, `remove <spec>` | deps | edit a dependency (`[kind:]name[@version]`) and re-sync |
| `b` | `build` | build | auto-sync then build the current folder |
| `r` | `run` | build | auto-sync, build if needed, launch (`r -- <args>` forwards args) |
| `t` | `test`, `stress` | quality | run this folder's `novium_stress` suite |
| `h` | `harden` | security | security & consistency gate (§4.2) |
| — | `self-update`, `up-self` | meta | upgrade NUPM itself from the registry |
| — | `init` | manifest | create a `novium.json` |
| — | `list`, `tree`, `why`, `info` | inspect | installed packages / dependency tree / provenance |
| — | `outdated`, `audit`, `verify`, `doctor` | inspect | staleness, coherence, checksums, toolchains |
| — | `manifest` | manifest | validate/print the manifest (`--json`) |
| — | `clean [--all]` | inspect | remove `.novium` artifacts (and lockfiles with `--all`) |
| — | `pack`, `publish` | registry | build a `.nupkg`, publish to a local registry |
| — | `cache list\|clean\|verify` | registry | manage the global package cache |
| — | `workspace status\|audit\|sync\|build` | workspace | orchestrate the whole monorepo |
| — | `serve` | registry | run the embedded HTTP registry |
| — | `export-c-deps` | build | regenerate `.novium-cdeps.json` for the C/C++ toolchain |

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
| `NOVIUM_CMD_TIMEOUT` | seconds before a declared build/run command is killed (default 600, clamped 10–86400) |
| `NOVIUM_CACHE_DIR` / `NOVIUM_PKG_CACHE` | override the global package cache root |

### 4.3 The Four Pillars (v1.1)

NUPM v1.1 closes the four gaps that separate a toy installer from a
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
  test`, `pixi run harden`, `pixi run lock-verify`).

The IaC is **machine-validated without the `pixi` binary**: `nupm h` (and
`tests/test_iac.py`) parse `pixi.toml`/`pyproject.toml` (TOML) and
`docker-compose.yml` (YAML) in-tree, asserting the required structure (project
name, non-empty string tasks, a `services` map, a `FROM` instruction) and that
the `pixi.toml` and `pyproject.toml` versions stay in lockstep. `docker compose
config` remains the authoritative Docker check in CI.

```powershell
docker compose config --quiet          # verify the compose file parses
docker compose run --rm upm            # run the unit suite in-container
docker compose run --rm ci             # tests + harden + lock verify
docker compose up registry             # serve the sample registry on :8900
pixi run test                          # same suite via pixi (where pixi is installed)
```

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

### `nupm workspace build [--profile release]`
Builds the entire stack in topological order:
1. `Novium Runtime` (CMake/Ninja)
2. `Novium Emulator` (CMake/Ninja)
3. `Novium Programming language` (Compiler/CLI)
4. `Novium AI compiler` (C++/Rust)
5. `Novium Virtualization engine` (Cargo)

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

---

## 10. Running Tests

NUPM v1.1 ships **108 unit tests** across thirteen suites covering manifests,
security, SemVer + backtracking resolution, deterministic lockfiles, handlers,
CLI, workspace integration, the smart build/run engine, the hardening gate,
isolated environments, platform-tag artifact selection, the pillar conformance
invariants, and Infrastructure-as-Code validation:

| Suite | File | Covers |
| --- | --- | --- |
| manifests | `tests/test_manifest.py` | roundtrip, SemVer parsing/comparison, version constraints |
| security | `tests/test_security.py` | ZipSlip, path traversal, checksums, C ABI buffers |
| resolver | `tests/test_resolver.py` | single/transitive/circular dependency resolution |
| **solver (new in v1.1)** | `tests/test_solver.py` | backtracking, newest-preference, unsat explanation, cycle detection, diamonds |
| **lockfile (new in v1.1)** | `tests/test_lockfile.py` | timestamp-independent contentHash, tamper detection, host markers, `nupm lock` |
| **environment (new in v1.1)** | `tests/test_env.py` | `nupm env create/show/clean`, activation scripts, `apply_to_environ` |
| **platform (new in v1.1)** | `tests/test_platform.py` | host identity, artifact ranking (binary > universal > sdist) |
| **pillars (new in v1.1)** | `tests/test_pillars.py` | handler/store-map conformance, env exposes real stores, lockfile reproducibility, solver topological order, compound constraints |
| **iac (new in v1.1)** | `tests/test_iac.py` | pixi/pyproject TOML structure + version lockstep, compose services, Dockerfile `FROM`, `nupm h` IaC findings |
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
Ran 108 tests in ~1.0s

OK
```

CI recommendation: run the suite, the deterministic-lockfile check, and the
hardening gate:

```powershell
python -m unittest discover -s tests
python nupm.py lock verify           # contentHash + checksum coherence
python nupm.py h --path ..           # fails on CRITICAL/HIGH findings
```
