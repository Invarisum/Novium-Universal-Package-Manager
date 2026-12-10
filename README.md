# Novium Universal Package Manager (NUPM) v1.4

> **The unified package, dependency, and asset manager engineered for everything in the Novium Software Stack.**
>
> **Release:** NUPM **v1.4-rc14** (`novium_upm` 1.4.0rc14 / edition 2024)
> **Install once, use everywhere:** one-line installers on GitHub releases, then `nupm --version` works on any machine.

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
  │ .nom/.nom/.nom│       │  Runtime/Emu  │ │ GGUF/LLM  │ │ Embeddings/FAISS │    │ MCP / Hermes  │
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

## 1. Quickstart

### Install once (from GitHub releases)

Repo: `Invarisum/Novium-Universal-Package-Manager`. Every release attaches
`install.sh`, `install.ps1`, and Windows executables.

**Linux / macOS:**
```bash
curl -fsSL https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.sh | bash
# add --yes to auto-approve the final dependency scan, or --global for a system install
```

**Windows — recommended: download and run `nupm-setup.exe` from the latest release.**
It installs NUPM into `%LOCALAPPDATA%\Novium\NUPM`, places `nupm.exe` and
`novium.exe` in `%LOCALAPPDATA%\Novium\bin`, adds that directory to your user
PATH, and verifies the install. No PowerShell execution-policy changes needed.
Double-clicking `nupm-setup.exe` works — it's a real executable, not a script.

**Windows (PowerShell one-liner — no file to download):**
```powershell
iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.ps1 | iex
# the installer asks once to scan/install missing tools; add -Yes to approve, -Global for all users
```

If you downloaded `install.ps1` instead of piping it, **do not double-click it** —
Windows opens `.ps1` files in Notepad. Either:
- Right-click `install.ps1` → **Run with PowerShell**, or
- Open PowerShell and run: `powershell -ExecutionPolicy Bypass -File install.ps1`, or
- Just use the one-liner above and skip downloading the file entirely.

> If PowerShell's execution policy blocks the script, run this first:
> ```powershell
> Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
> ```

> **Windows SmartScreen:** Because the Windows installer is an unsigned PyInstaller
> executable, Microsoft Defender SmartScreen may show "unknown publisher" on first
> run. Click **More info → Run anyway**, or right-click the file → **Properties** →
> **Unblock**. For details on distribution, signing, and avoiding SmartScreen, see
> [docs/WINDOWS.md](docs/WINDOWS.md).

The script installer downloads a **lean source bundle** (`nupm-source.zip`, a
few MB) instead of the full GitHub tarball (which includes ~130 MB of CI
build artifacts), caches every download, streams it with a live progress bar /
ETA / rotating jokes, and extracts it with the OS's native `tar.exe`/ZIP APIs.
Downloads are verified against the release's `SHA256SUMS` and unblocked
automatically; whenever a Python 3.10+ interpreter
is available, the installer uses script shims rather than unsigned EXEs — so
Defender SmartScreen should not interrupt every command. Interpreters are
selected with the exact `py -3.X` version (3.13, 3.14 and newer included), not
a bare `python`, which may not exist on the machine.

It installs NUPM under `~/.novium/nupm` (POSIX) or
`%LOCALAPPDATA%\.novium\nupm` (Windows), and drops `nupm`/`novium` shims on
`~/.local/bin` (POSIX) or `%LOCALAPPDATA%\novium\bin` (Windows). The console
stays open when finished (pass `-NoPause` for automation) and prints the
essential next commands. Then:

```bash
nupm --version
nupm setup               # fresh-PC onboarding: scan tools, install with approval, register globally
nupm quickstart          # friendly first-run check: manifest, tools, next steps
nupm init my-app --kind lang
```

### llama.cpp + dev tools (`nupm dev-tools`)

```bash
nupm dev-tools            # or: nupm dev / nupm llama
nupm dev-tools --yes --jobs 6
```

Installs the latest llama.cpp release plus the Rust toolchain components
(cargo, clippy, rust-std, rust-docs). Downloads run in parallel with a
per-component progress bar, transfer rate and ETA, followed by an
`installed <size>` line for each component — the same readable style rustup
uses. Override the toolchain with `NOVIUM_RUST_VERSION` / `NOVIUM_RUST_DATE`,
or point `NOVIUM_LLAMA_URL` at a specific release ZIP.

### Fresh-PC onboarding (`nupm setup`)

On a new machine — especially one with nothing preinstalled — `nupm setup` is
the explicit command that makes the host usable:

```powershell
nupm setup               # scan + approve fixes + register (per-user)
nupm setup --global      # machine-wide install (prompts for elevation)
nupm setup --dry-run     # print the plan without changing anything
nupm setup --only python,git --with-optional
```

It probes for Python 3.10+, git, curl, pip and optional build tools, shows each
missing/outdated item with the exact command that would fix it, asks for
approval before installing anything, then writes `nupm`/`novium` launchers,
persists them on PATH, installs the PowerShell/shell profile snippet and
verifies them. Nothing is installed without an explicit command or `--yes`.
`nupm doctor` reports registration/PATH/PowerShell-policy health.

Want to verify the blank-machine flow without changing anything?

```bash
nupm setup --simulate-fresh           # pretend no tools exist, print the plan
nupm setup --simulate-fresh --json    # machine-readable plan
```

This is the exact logic used on a PC with no Python, git or curl; it never runs
an install.

### Boredom relief (`nupm fun`)

When the installs are done: `nupm fun` lists the distractions.

```bash
nupm fun                       # list every action
nupm fun fortune               # fortune cookie
nupm fun fact                  # a real fact
nupm fun quote                 # programmer quote
nupm fun dadjoke               # groan-worthy
nupm fun magic8ball "will it work?"
nupm fun coinflip
nupm fun ascii cat             # logo | cat | shrug | ship
nupm fun roast --target "the build server"
nupm fun blame --target "the compiler"
nupm fun excuse
nupm fun timer 10              # seconds
nupm fun pomodoro 25           # minutes
nupm fun countdown 5
nupm fun clock
```

All output is themed and safe on legacy consoles; timed toys are Ctrl-C friendly
and never prompt.

### Benchmarks

`nupm benchmark` prints the numbers that affect day-to-day use. It is fully
local (no network), uses medians of repeated runs, and works on a fresh PC.

```bash
nupm benchmark                  # default: 3 runs, ETA for a 150 MB installer
nupm benchmark --runs 5 --size 300
nupm benchmark --json           # machine-readable results
```

Sample output (Windows, warm file cache; your numbers will differ):

```
+─ Benchmarks  (median of runs) ───────────────────────────────────────+
|   cold CLI startup                    74.8 ms                       |
|   parser build                        25.0 ms  (40 ops/s)           |
|   tool scan (3 tools)                149.2 ms                       |
|   registry index (local)               0.6 ms                       |
|   install verify/copy (150 MB)       245 MB/s  ->  ETA 0.6 s         |
+──────────────────────────────────────────────────────────────────────+
```

For warm commands the native `nupm-fast` client talks to the persistent
`nupm daemon` (started by the installer): `--version`, joke/fun commands,
typo correction and all daemon-backed commands complete in ~10–25 ms on
Windows — comfortably under the 100 ms target. The installer, generated shell
profiles and the Python CLI itself start the daemon in the background, so it
survives restarts without manual action (`nupm daemon start` still works, and
`NOVIUM_NO_AUTODAEMON=1` disables auto-start). The Python CLI remains the
fallback when the helper is unavailable.

- **cold CLI startup** — a real subprocess imports the CLI and builds the
  parser (lazy handlers/helpers keep this near Python's own startup cost).
- **parser build / tool scan / registry** — in-process medians; tool detection
  is disk-cached across processes (6 h TTL) so steady-state scans are cheaper
  than the number shown, which forces a refresh.
- **install verify/copy** — writes and SHA-256-verifies an 8 MiB disk-backed
  sample, then extrapolates the measured throughput to `--size` MB. It is a
  local-disk proxy for the install step, not a network download estimate;
  downloads report their own real ETA during transfer.

**Prerequisite:** Python 3.10+ for the script installers (located automatically).
The Windows `nupm-setup.exe` bundles its own Python — no prerequisite.

### From source checkout

```bash
python novium-upm.py <command>
# or
pip install -e .
```

### Shell wrappers (`bin/`)

- **PowerShell:** `bin/nupm.ps1`
- **Windows CMD:** `bin/nupm.cmd`
- **Bash / POSIX:** `bin/nupm`

### Tiny commands (memorize these)

Every member folder also carries a `nupm.py` shim, so from **any** project directory:

| Command | Full form | What it does |
|---------|-----------|--------------|
| `i` | `install` | Sync/resolve dependencies → `novium.lock.json` |
| `b` | `build` | Auto-sync deps → build (zero-config detection, see below) |
| `r` | `run` | Auto-sync → build if needed → launch the app |
| `t` | `test` | Run declared or auto-detected test task, else the stress suite |
| `up` | `update` | Bump deps to newest compatible versions |
| `h` | `harden` | Security & consistency gate |

Each one **auto-syncs dependencies first** when `novium.json` changed or the lockfile is stale — no manual sync ever needed.

**Zero-config tasks.** A manifest `ecosystem.nupm.<task>` command always wins, but NUPM also infers build/run/test/lint from the project itself: `package.json` scripts (`npm`/`pnpm`/`yarn run …`), Makefile targets (`make …`), and conventional commands for Cargo, Go, CMake and Python (`cargo test`, `go test ./...`, `ctest`, `python -m pytest -q`, `ruff check .`). Most projects need no task declarations at all.

---

## 2. Core concepts

| Concept | Where | What it is |
|---------|-------|------------|
| **Manifest** | `novium.json` | Declares your project: name, version, kind, and dependencies across 8 domains |
| **Lockfile** | `novium.lock.json` | Deterministic, content-hash pinned resolution (byte-reproducible, no timestamp by default) |
| **Global cache** | `~/.novium/pkg` | Content-addressed package store, shared across all projects |
| **Project store** | `.novium/packages/` | Per-project copy/link of installed packages |
| **Registered source** | `~/.novium/registered-sources.json` | Local file/dir or cloud URL NUPM watches by checksum; edits propagate everywhere |

---

## 3. NUPM's own runtime & version manager

NUPM ships with its own runtime family (the Novium language `.nom`/`.nom`/`.nom` toolchain and the native `libnovium_runtime`). Runtimes are versioned like any other package and managed with `nupm runtime`:

```bash
# Install a runtime from a local directory or URL
nupm runtime install novium-lang@1.0.0 /path/to/novium-lang --kind lang --active

# List installed runtimes (* marks active)
nupm runtime list

# Switch the active runtime
nupm runtime use novium-lang@1.0.0 --kind lang

# Show the active runtime
nupm runtime current

# Remove a runtime
nupm runtime remove novium-lang@1.0.0 --kind lang
```

The active runtime is what `nupm r` / `nupm b` resolve against when building or running Novium-language projects.

### `novium` - the runner/builder, and `nupm novium` for the family

The `novium` executable is the day-to-day **runner/builder** for the Novium
stack. It exposes only the dev-loop actions - build, run, test and lint - and
targets either the current project or any workspace member:

```bash
novium build                   # build the current project
novium b runtime               # build the runtime member
novium run runtime -- --flag   # run a member with arguments
novium t emulator              # test the emulator member
novium lint runtime            # run the runtime member's lint task
novium --dry-run b runtime     # print the delegated nupm command
```

The rest of the family (member listing, toolchain install, `use`/`current`,
runtime management, and the other per-member actions) lives under the
`nupm novium` subcommand. It reads the same `novium.workspace.json` as
`nupm workspace`, so every stack member is a first-class target:

```bash
nupm novium list               # list every family member (with version + role)
nupm novium runtime            # details for one member
nupm novium runtime install    # install the runtime toolchain
nupm novium i runtime          # shorthand for `nupm novium runtime install`
nupm novium i lang             # `lang` -> language, `emu` -> emulator, ...
nupm novium use runtime        # make it the active toolchain
nupm novium runtime current    # show the active toolchain
nupm novium doctor runtime     # run `nupm doctor` inside the member folder
```

Aliases cover the whole family: `lang`, `rt`, `emu`, `aicomp`, `virt`, `rag`,
`ingest`, `mind`, `ghe`, `nupm`, `tf`, `eda`. Actions `install/i`, `build/b`,
`run/r`, `test/t`, `stress`, `lint`, `doctor`, `manifest`, `audit`, `outdated`,
`use`, `current` and `remove` are accepted before or after the member name.
Both commands are available after the one-line install, or from a source
checkout via `python novium.py` / `bin/novium` (runner) and
`python novium-upm.py` / `bin/nupm` (NUPM).

### Shell integration: `nupm shell init`

Take control of the shims and the `NOVIUM_*` environment variables from your
shell. PowerShell resolves functions ahead of executables, so the generated
`nupm` / `novium` / `novium-upm` functions win over the installed shims:

```bash
nupm shell init powershell                       # print a profile snippet
nupm shell init powershell --install             # append it to $PROFILE
nupm shell init pwsh --env NOVIUM_TARGET=novium_n1 --install
nupm shell init bash >> ~/.bashrc
```

The snippet sets the `$env:NOVIUM_*` values and adds `Novium-Env-List`,
`Novium-Env-Set`, `Novium-Env-Clear`, `Novium-Path-Add` and `Novium-Which`
helpers. With `--root DIR` (auto-detected from a source checkout) the shims
route through `python novium.py` / `novium-upm.py`; otherwise they delegate to
the real PATH shim. Remove it by deleting the block between the
`>>> nupm shell init >>>` / `<<< nupm shell init <<<` markers. `$env:` itself
cannot be shadowed by a function, so the snippet controls its contents instead.

### Software accounting & toolchain coordination

NUPM/novium do not replace cmake, gcc, ninja, cargo, pip, uv, go or apt — they
work with them. A global ledger (`~/.novium/installed.json`) and a per-project
record (`.novium/installed.json`) track what is installed and which project uses
it. Detection and the ledger refresh automatically on install and on every
build/run/test plan.

```bash
nupm software scan                 # detect tools, update both ledgers
nupm software list --json          # show the global ledger
nupm software recommend            # missing tools + upgrade suggestions
nupm toolchain detect --json       # what is on PATH right now
nupm toolchain exec --tool cmake -- --version
nupm toolchain shims               # wrappers in .novium/toolchain/bin
```

`nupm toolchain shims` writes wrappers that apply the project's isolated
environment before launching each real tool, and prepends that directory to
the environment's `PATH`. From then on cmake/cargo/pip/go/etc. run "through"
NUPM and see the same locked packages. Recommendations are advisory only —
they print the exact command (apt/pip/uv/cargo/go) for the user to run; NUPM
never installs or upgrades external tools silently. The same commands are
available as `nupm novium software ...` / `novium software ...` and
`nupm novium toolchain ...` / `novium toolchain ...`. See `docs/SOFTWARE.md`.

### Sharing files on the local network

`nupm share` is a small stdlib HTTP peer, bound to loopback unless you opt in
to a LAN address:

```bash
nupm share serve --dir ./dist --host 0.0.0.0 --port 8901 --token secret --allow-upload
nupm share list 192.168.1.20:8901 --token secret
nupm share pull 192.168.1.20:8901 model.gguf -o ./models --sha256 <digest>
nupm share push 192.168.1.20:8901 ./my-file.bin --token secret
```

Names are validated against traversal/symlink escapes, the token is compared in
constant time, uploads are size-capped, and transfers are atomic. For moving a
project's dependencies between machines, `nupm cache share` creates a bundle
restorable with `nupm cache import <archive>`.

---

## 4. Everyday options

These global flags work on every command and are inherited by nested
`novium`/`nupm novium` dispatch:

| Flag | Environment | Effect |
|------|-------------|--------|
| `--quiet` | `NOVIUM_QUIET=1` | Only essential output |
| `--json` | `NOVIUM_JSON=1` | Machine-readable output where supported |
| `--yes`, `-y` | `NOVIUM_YES=1` | Accept confirmation prompts |
| `--non-interactive` | `NOVIUM_NON_INTERACTIVE=1` | Never prompt; decline safely |
| `--verbose` | `NOVIUM_VERBOSE=1` | Include tracebacks/context |
| `--explain` | `NOVIUM_EXPLAIN=1` | Include policy/audit context |
| — | `NOVIUM_AGENT=1` | Preset: quiet + json + non-interactive |

Failures end with one actionable `Try: <command>` line. Large downloads show
throttled progress with a real ETA; tiny files and quiet/JSON mode stay silent.
See `docs/UX.md` and `docs/JSON_SCHEMA.md`.

---

## 5. Commands by category

### Dependencies & install

| Command | Purpose |
|---------|---------|
| `nupm init <name>` | Create a `novium.json` manifest |
| `nupm add <spec>` | Add & install a dependency (`[kind:]name[@version]`, URL, or `--editable <path>`) |
| `nupm remove <pkg>` | Remove a dependency & re-sync |
| `nupm install` / `i` | Resolve + install all declared deps, write the lockfile |
| `nupm i <pkg>` / `nupm install <pkg>` | Add & install one package; family aliases (`compiler`, `runtime`, `emulator`, `lang`, `upm`) install the matching toolchain as active (`nupm i compiler` == `nupm runtime install novium-compiler <version> <member-path> --kind compiler --active`) |
| `nupm sync` | Re-synchronize deps with the lockfile (`--frozen` supported) |
| `nupm update` / `up` | Update deps to newest compatible versions (`--bump patch\|minor\|major`) |
| `nupm upgrade` | Alias for `update` |
| `nupm reinstall` | Force re-download/re-install all locked packages, bypassing cache |
| `nupm install --target NAME` | Select target-specific artifacts (e.g. `novium_n1`), falling back to universal ones; recorded in the lockfile |
| `nupm i --estimate` / `nupm install --estimate` | Preview the resolution plan, archive sizes and a rough download time (changes nothing) |

### NUPM's own install engine

NUPM can install external tools **itself** — no winget, apt, pip or brew needed.
It downloads vendor release archives directly, verifies and safely extracts
them into a private store (`%LOCALAPPDATA%\Novium\tools` on Windows,
`~/.novium/tools` elsewhere), writes launchers into the global bin directory,
and records everything in `tools/installed.json`.

Built-in recipes: `python` (Windows embeddable runtime), `uv`, `cmake`, `ninja`,
`node` and `go`. Other tools (e.g. `cargo`, `git`) still print a manual command.

```bash
nupm i uv 0.5.0                 # direct download + private install
nupm i python 3.13.2            # direct Python runtime install
nupm setup --only python,uv --with-optional --yes
nupm i --global uv              # machine-wide launchers
```

Override locations with `NOVIUM_TOOLS_DIR`. Downloads can be pinned to an exact
SHA-256 via the engine API (`nupm.engine.install(..., sha256=...)`).

For a full command reference see [COMMANDS.md](COMMANDS.md); for CI setup and
parallel self-hosted runners see [docs/CI.md](docs/CI.md).

**Install anything from a URL** using the same engine — no recipe required:

```bash
nupm i --from-url https://example.com/tool-2.0-win-x64.zip \
       --name tool --exe bin/tool.exe --archive zip --version 2.0
nupm i --from-url https://example.com/portable-tool.exe --name tool --archive none
nupm i --from-url https://example.com/tool.tar.gz --name tool \
       --sha256 <hex>                     # archive type is auto-detected
```

NUPM downloads (and verifies), extracts safely into the private store, finds
the executable, writes global shims and records the install. Use `--exe`
(repeatable) when the binary isn't auto-detectable. `--archive none` treats the
URL as a standalone executable.

If your network intercepts TLS (corporate proxy / missing CA), NUPM retries the
download with Windows' own `curl.exe`, which uses the OS certificate store. As
a last resort, `--insecure` (or `NOVIUM_INSECURE_DOWNLOAD=1`) skips verification
and prints a warning — only use it on a trusted network.

`nupm i python 3.14.0` also checks the Windows `py` launcher (`py -3.14`) before
downloading, so versions above 3.13 installed via `py` are recognised.

### Installing external tools with a version

External tools are installed through NUPM's onboarding engine, and a version can
be given as a second argument or with `@`:

```bash
nupm i python 3.13.2          # pinned Python (winget --version on Windows)
nupm i python@3.13.2          # same thing
nupm i uv 0.5.0               # pinned uv
nupm i --global python 3.13.2 # machine-wide (needs elevation)
```

Without a version, an already-satisfied tool is reported as installed; with a
version, NUPM plans the exact upgrade/downgrade. Manual-only tools (for example
`cargo` on Windows) print the command to run yourself.

### Example: installing `uv`

`uv` is an external Python tool, not a package in the bundled offline registry,
so NUPM installs it via onboarding, a profile, or a backend. Pick one route:

**1. Onboarding (works on a fresh PC, asks before installing)**

```bash
nupm setup --only uv --with-optional            # scan, show the plan, approve
nupm setup --only uv --with-optional --yes      # non-interactive / scripts
nupm setup --only uv --with-optional --global   # machine-wide (needs elevation)
```

Example plan (dry run, nothing changed):

```
+─ System scan  (user) ─────────────────────────+
|   x uv  missing                               |
+───────────────────────────────────────────────+

 -- Proposed actions  (1) --
  * install uv  winget install --id astral-sh.uv ... --scope user
```

**2. Developer profile (installs `uv` alongside python, rust, go, cmake, …)**

```bash
nupm i --dev                 # add the dev profile to the manifest and install it
nupm i --dev --estimate      # preview packages, sizes and download ETA first
```

**3. Delegate to a package manager you already have**

```bash
nupm i uv --via pip          # pip install uv, recorded in the software ledger
nupm i requests --via uv     # once uv exists, use it as NUPM's Python backend
```

Afterwards `nupm toolchain detect` lists it and `nupm software list` records its
version and path. To pin it into a project manifest as a normal dependency,
register your own source with `nupm register-local` / `nupm register-cloud`
first — the bundled offline registry intentionally ships only NUPM sample
packages.

### Local file & cloud source tracking (live sync)

| Command | Purpose |
|---------|---------|
| `nupm register-local <name> <path>` | Register a local file/directory as a watched source |
| `nupm register-cloud <name> <url>` | Register a cloud URL as a watched source |
| `nupm register list` | List all registered sources + projects using them |
| `nupm register sync` | Re-install changed sources into **every** project that uses them |
| `nupm register remove <name>` | Drop a registered source |

Register once, then `nupm add <name>` depends on it. When the source changes, `nupm install` picks it up automatically, and `nupm register sync` propagates the change to all projects.

### External package managers (unified facade)

NUPM can drive the package managers you already use. Every operation is
recorded in the software ledger, and `--via` never uses a shell:

```bash
nupm i requests --via pip                 # or uv, cargo, go, apt
nupm remove requests --via pip
nupm list --via cargo
nupm search numpy --via pip --dry-run
```

`apt` requires explicit `--yes` and is never automated. See `docs/SOFTWARE.md`.

### Task trust

Declared or auto-detected build/run/test/lint commands execute with `shell=True`
(like `npm run`). NUPM asks once per command and remembers the decision:

```bash
nupm t                                    # first use prompts
nupm task allow "python -m pytest -q"     # remember an approval
nupm task trust                           # show policy + counts
NOVIUM_TASK_POLICY=always nupm t          # opt in for automation
NOVIUM_TASK_POLICY=never nupm t           # deny all tasks
```

Trust data lives in `.novium/task-trust.json` and is keyed by a SHA-256 of the
command. In non-interactive contexts tasks are denied unless `--yes` or an
`always` policy is set.

### Plugins & scaffolding

```bash
nupm plugin list                       # discover installed plugins
nupm plugin enable <name>              # third-party commands/hooks
nupm new list                          # built-in templates
nupm new python my-app                 # scaffold a project
```

Workspace members resolve to each other locally during install; use
`nupm workspace link` to inspect the local links. See `docs/SOFTWARE.md`.

A composite GitHub Action is available at `.github/actions/setup-nupm` and
portable Linux/macOS artifacts are built by `scripts/build_linux_packages.py`.

### One-off execution

| Command | Purpose |
|---------|---------|
| `nupm x <spec> [args...]` | Run a package **without** touching `novium.json` or the lockfile |

Resolves + fetches into a temp directory, runs its entrypoint, leaves your project untouched.

### Maintenance

| Command | Purpose |
|---------|---------|
| `nupm prune [--dry-run] [--yes] [--json]` | Remove packages not required by `novium.json` |
| `nupm config [get\|set\|list] <key> [value]` | Manage configuration values |
| `nupm export [--out FILE] [--dry-run] [--json]` | Export manifest + lockfile + locked packages to a tarball |
| `nupm import <archive> [--dry-run] [--json]` | Restore a project export tarball + run install |
| `nupm cache [list\|clean\|verify\|objects\|gc\|du\|share\|export\|import]` | Manage the global package cache (`du` = disk usage, `share` = project bundle) |
| `nupm clean [--all] [--software NAME]` | Remove project `.novium/` artifacts |

### Git cooperation

| Command | Purpose |
|---------|---------|
| `nupm git ignore [--path DIR]` | Append Novium entries (`.novium/`, `vendor/`, `dist/`, `*.nupkg`) to `.gitignore` |
| `nupm git status [--path DIR]` | Show tracked/ignored/untracked status of Novium files |
| `nupm git init [--path DIR]` | `git init`, add `.gitignore`, commit `novium.json` |

### Inspect

| Command | Purpose |
|---------|---------|
| `nupm list [--kind K] [--json]` | List locked packages |
| `nupm tree` | Display dependency tree |
| `nupm why <pkg>` | Explain why a package is present |
| `nupm why-not <name>@<version>` | Explain whether a version is installable under the current constraints |
| `nupm info <pkg> [--registry URL]` | Show package details (cache/lockfile, or registry lookup) |
| `nupm outdated [--workspace] [--json] [--digest]` | Show newer versions matching each requirement; `--digest` prints grouped upgrade commands |
| `nupm verify` | Verify installed packages vs. lockfile checksums |

### Registry & publishing

| Command | Purpose |
|---------|---------|
| `nupm pack [path]` | Pack directory into `.nupkg` archive |
| `nupm publish [path]` | Publish to a local registry |
| `nupm serve [--dir DIR] [--port PORT]` | Start local HTTP package registry |
| `nupm index {pypi\|crates} <name>` | Query an upstream ecosystem index |

A small registry is bundled in `registry/`, so NUPM works offline out of the box.
Point any registry-aware command at the directory (or its `registry.json`):

```bash
nupm --registry registry search
nupm --registry registry info hello-novium
nupm --registry registry install novium-std-math
```

It contains `hello-novium` (two versions), `novium-std-math` (with a transitive
dependency), a header-only `cabi` sample and a `python` helper. See
`registry/README.md`; regenerate it with `python scripts/gen_registry.py`.
Relative package URLs in a custom index resolve against the index location.

> **NUPM does not automatically search the internet.** By default it resolves
> packages only from the local cache and the registry you point it at
> (`--registry URL`, `NOVIUM_REGISTRY`, or the bundled `registry/`). `nupm
> search` and `nupm install` will *not* scan the web for a package — if nothing
> is found you get a "not found" error, not a silent download.
>
> To fetch from the internet you must opt in explicitly:
> - `nupm --registry https://example.com/registry.json search <pkg>`
> - `nupm install --registry https://example.com/registry.json <pkg>`
> - `nupm i --from-url https://example.com/tool.zip --name tool --exe bin/tool.exe`
>
> For installing Python/Runtimes directly (downloading from a vendor URL), use
> `nupm i python@3.13.17` (or `nupm i python 3.13.17`) — the `@version` form
> triggers a direct toolchain download rather than a registry lookup.

### Supply chain

| Command | Purpose |
|---------|---------|
| `nupm sbom [--format cyclonedx\|spdx] [--workspace] [--diff A B]` | Emit a CycloneDX/SPDX SBOM from the lockfile |
| `nupm licenses [--allow A,B] [--deny X,Y] [--strict]` | License inventory + policy gate |
| `nupm audit [--advisories FILE] [--no-vuln] [--json]` | Manifest/lockfile audit + offline OSV-style vulnerability scan |
| `nupm keygen [--out DIR]` | Generate Ed25519 signing keypair |
| `nupm sign-index [--key FILE]` | Sign a local `registry.json` |
| `nupm trust [list\|add\|remove\|rotate]` | Manage pinned publisher keys (TOFU) |

### Meta

| Command | Purpose |
|---------|---------|
| `nupm self-update [--check]` / `up-self` | Check versions; reinstalling the local checkout requires `NOVIUM_SELF_UPDATE_LOCAL=1` |
| `nupm completion <bash\|zsh\|powershell>` | Print a shell completion script |
| `nupm shell init <powershell\|pwsh\|bash\|zsh>` | Print/install shim overrides + `NOVIUM_*` `$env:` setup |
| `nupm shell prompt [--theme plain\|compact\|color\|minimal]` | Compact one-line status for shell prompts |
| `nupm quickstart` | Friendly first-run check |
| `nupm explain [command] [--json]` | Policy, audit history and tool context (or deep-dive a failed command) |
| `nupm doctor [--registry URL] [--repair] [--fix]` | Diagnostics; `--fix` applies safe repairs in one shot |
| `nupm manifest [--path DIR] [--json]` | Validate/print the project manifest |
| `nupm lock <verify\|hash\|show>` | Deterministic lockfile utilities |
| `nupm env <create\|show\|activate\|clean\|run>` | Isolated environment management |
| `nupm vendor [--out DIR] [--dry-run] [--offline] [--json]` | Materialize locked tree into `./vendor` |
| `nupm fetch \| download <url>... [--from FILE] [--background]` | Parallel checksum-verified downloader; manifest lines are `url [dest] [sha256]` |
| `nupm stress [--tier quick\|standard\|ruthless\|apocalypse]` | Run the Universal Stress Framework |
| `nupm ci \| check` | One-shot gate: sync→build→test→harden→lock→audit→sbom |
| `nupm job <list\|status\|cancel>` | Background job management |
| `nupm fix [--yes]` | Diagnose & auto-repair common project issues |
| `nupm rollback [--yes]` | Revert to previous install snapshot |
| `nupm bundle <create\|list\|install\|remove>` | Named package bundles |
| `nupm joke` | Print a package-manager-themed joke |

### Workspace & live-source automation

| Command | Purpose |
|---------|---------|
| `nupm workspace install [--members A,B] [--frozen] [--offline]` | Resolve/install every workspace member (or a subset) in one pass |
| `nupm register watch [--interval N]` | Poll registered sources and auto-propagate changes (Ctrl-C to stop) |
| `python scripts/gen_c_abi.py [--check]` | Regenerate / verify the Python C-ABI codes from `novium_pkg_abi.h` |

The `nupm novium` family CLI also accepts `outdated`, `ci` and `check` as per-member actions.

---

## 6. Configuration

Config values resolve in priority order:
1. CLI flags / environment variables
2. `NOVIUM_CONFIG` env var (explicit path)
3. `./nupm.conf` (project-local)
4. `~/.config/nupm/nupm.conf` (XDG)
5. `~/.novium/nupm.conf` (legacy)

```toml
# ./nupm.conf
registry = "http://internal.registry.example"
jobs = 16
graceful = true
require_signature = true
publisher_key = "base64-ed25519-public-key"
```

### Environment variables

| Variable | Effect |
|----------|--------|
| `NOVIUM_REGISTRY` | Default registry URL/path |
| `NOVIUM_CACHE_DIR` / `NOVIUM_PKG_CACHE` | Override global cache root |
| `NOVIUM_JOBS` | Default parallel fetch workers (default 8) |
| `NOVIUM_OFFLINE=1` | Never touch the network |
| `NOVIUM_FROZEN=1` | Install verbatim from lockfile |
| `NOVIUM_REQUIRE_SIGNATURE=1` | Fail-closed on unsigned registries |
| `NOVIUM_PUBLISHER_KEY` | Default Ed25519 publisher public key (base64) |
| `NOVIUM_ALLOW_SOURCE=0` | Disable building from source |
| `NOVIUM_GRACEFUL=1` | Skip failed packages, keep running |
| `NOVIUM_MAX_DOWNLOAD_BYTES` | Per-file size cap |
| `NOVIUM_TROLL=1` | Opt into troll mode — jokes appended to error messages |
| `NOVIUM_RUNTIMES_DIR` | Override runtime store location |
| `NOVIUM_TARGET` | Default build target for artifact selection (e.g. `novium_n1`) |

### Troll mode (`NOVIUM_TROLL=1`)

Because even package managers need a sense of humor:

```bash
export NOVIUM_TROLL=1
nupm info nonexistent-pkg
# Package 'nonexistent-pkg' not found in cache or local project.
# Tip: try 'nupm joke' — "It works on my machine. Your machine is clearly jealous."
```

Opt in with `NOVIUM_TROLL=1|true|yes|on`. Error messages get a random dad joke appended. Run `nupm joke` anytime for on-demand humor.

---

## 7. Universal manifest (`novium.json`)

```json
{
  "name": "my_novium_application",
  "version": "1.0.0",
  "edition": "2024",
  "kind": "lang",
  "description": "Multi-tier Novium application",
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
      "symbols": ["novium_runtime_init", "novium_eval_bytecode"]
    }
  ],
  "model_dependencies": [
    {
      "name": "gemma-2b-health-edge",
      "version": "2.6.0",
      "format": "gguf",
      "quantization": "q4_k_m"
    }
  ],
  "build": { "target": "native", "profile": "release" }
}
```

Eight package domains are supported: `lang`, `cabi`, `model`, `dataset`, `crate`, `python`, `skill`, `hardware`.

---

## 8. Supply chain & security

- **Deterministic lockfiles** — `contentHash` over pins only (no timestamp), host markers included; byte-reproducible by default
- **Content-addressed cache** — package trees stored once under content hash, hardlinked into project stores
- **Supply-chain signing** — Ed25519 signed indexes & archives with TOFU trust store; `--require-signature` fails closed
- **ZipSlip defense** — archive extraction rejects path traversal
- **Atomic writes** — manifests and lockfiles written via temp file + atomic replace
- **SBOM** — CycloneDX 1.5 / SPDX 2.3, byte-reproducible, with `--diff` for CI drift detection
- **License policy** — `--allow`/`--deny`/`--strict` gating, versioned policy files
- **Locked TOFU trust** — explicit pins disable auto-pinning; `--require-signature` without a trust store fails closed
- **Credential redaction** — tokens in errors/logs are masked; registry credentials only go to the configured host
- **Audit log** — hash-chained `~/.novium/audit.log`; inspect with `nupm explain`
- **Strict paths** — traversal/symlink guards on cache, imports, downloads and LAN sharing

---

## 9. Testing & CI

```bash
python -m pytest tests -q                     # 2,193 tests + 490 subtests
python -m ruff check .                         # lint
python -m mypy nupm                            # type check
python novium-upm.py lock verify               # contentHash + checksums
python novium-upm.py h --path .                # hardening gate (CRITICAL/HIGH fails)
```

CI runs on every push via `.github/workflows/ci.yml` (Python 3.10–3.13 on Linux + Windows, coverage, hardening gate, lockfile integrity, installer syntax checks). Releases are cut by pushing a `v*` tag — `.github/workflows/release.yml` builds the Windows EXEs and attaches `nupm-setup.exe`, `nupm.exe`, `novium.exe`, `install.sh` and `install.ps1`.

---

## 10. Bootstrap installer (GitHub releases)

Push a `v*` tag to create a release. The CI workflow builds the Windows EXEs on
`windows-latest` and attaches:

- `nupm-<version>.msi` — per-user MSI installer (no admin needed)
- `nupm-setup.exe` — self-installing Windows setup
- `nupm.exe`, `novium.exe` — standalone Windows binaries
- `scripts/install.sh` — POSIX one-liner
- `scripts/install.ps1` — PowerShell one-liner

Build locally with `python scripts/build_windows_installer.py` (EXEs) and
`python scripts/build_windows_msi.py` (MSI, after `powershell -File
scripts/install_wix.ps1`). Artifacts land in `dist/windows/`.

`nupm self-update` downloads the published artifact, verifies its SHA-256 and
Ed25519 signature from the trust store, then installs it. `nupm self-update
--check` only reports versions. See `docs/SECURITY.md`.
Script installers download the release tarball (git-clone fallback), install
under `~/.novium/nupm`, and put `nupm` on PATH. After install:

```bash
nupm --version
nupm init my-app --kind lang
```

---

## 11. Contributing

1. Fork the repo, create a feature branch
2. Make changes, add tests under `tests/`
3. Run `python -m pytest tests -q`
4. Run `python -m ruff check .` and `python -m mypy nupm`
5. Run `nupm h --path .` (hardening gate)
6. Commit with GPG signing (`git commit -S`) using key `192AC7A0CB8D808D`
7. Push a `v*` tag to trigger the release workflow

---

*Built for the Novium Software Stack — one manager, eight domains, infinite dependencies.*
