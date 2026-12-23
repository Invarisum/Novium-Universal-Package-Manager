<p align="center"><img src="docs/assets/logo-nupm.gif" width="190" alt="NUPM logo — a package hexagon whose progress bar turns into a snake reaching a success button"></p>

# Novium Universal Package Manager (NUPM)

[![CI](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml/badge.svg)](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml)
[![Coverage](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/coverage-combined.yml/badge.svg)](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/coverage-combined.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#platform-privacy--license)
[![App release](https://img.shields.io/badge/App%20release-X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum/status/2132014693254611197)
[![Project](https://img.shields.io/badge/Project-%40Invarisum%20on%20X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum)
[![YouTube](https://img.shields.io/badge/YouTube-%40Invarisum-FF0000?logo=youtube&logoColor=white)](https://www.youtube.com/channel/UCoTkD_IypuR42tL2a1QYJBg)
[![GitHub stars](https://img.shields.io/github/stars/Invarisum/Novium-Universal-Package-Manager)](https://github.com/Invarisum/Novium-Universal-Package-Manager/stargazers)
[![Release](https://img.shields.io/github/v/release/Invarisum/Novium-Universal-Package-Manager?label=latest%20release)](https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Invarisum/Novium-Universal-Package-Manager/total)](https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest)
[![Website](https://img.shields.io/badge/Website-invarisum.pages.dev-brightgreen.svg)](https://invarisum.pages.dev)
[![][WARNING]](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml)
  :warning: **Terminal color test is environment-dependent** — the `test_render_prompt_color` test checks for ANSI escape codes; it requires `NO_COLOR` unset and `TERM` set to a color-capable terminal (e.g., `xterm`). In CI runners with `NO_COLOR=1` or `TERM=dump`, the test renders plain text and will appear to fail. This is not a code bug.
:warning: **Small-model testing constraint** — due to insufficient hardware and nearly zero budget, only 0.6B and 4B models were tested. Feedback and improvement ideas are welcome.

**Turn a fresh Windows, Linux or macOS machine into a ready-to-code,
local-AI development machine — and reuse one cache across projects.**

> **v1.4-l2 — first stable release.** 2,800+ tests, 100% statement + branch
> coverage on the combined Linux/Windows CI gate (macOS workflow is manual-only),
ruthless-tier stress
> run clean. Upgrading from a beta? Everything below works out of the box,
> and `nupm log` / `nupm restore` can undo anything NUPM touches.

![NUPM terminal demo](docs/assets/nupm-demo.gif)

## Watch — the v1.4 launch videos

<p align="center">
  <a href="https://youtu.be/h1oOB1P85ZE"><img src="https://i.ytimg.com/vi/h1oOB1P85ZE/maxresdefault.jpg" alt="Official demo of NUPM stable v1.4 (video)" width="300"></a>
  <a href="https://youtu.be/YPLr88nfEQo"><img src="https://i.ytimg.com/vi/YPLr88nfEQo/maxresdefault.jpg" alt="Using NUPM the wrong way (video)" width="300"></a>
  <a href="https://youtu.be/2Bcj2riovYg"><img src="https://i.ytimg.com/vi/2Bcj2riovYg/maxresdefault.jpg" alt="NUPM Speedrun (video)" width="300"></a>
</p>

1. [Official demo video](https://youtu.be/h1oOB1P85ZE) — the 80-second tour: scan, search, preview, install, tamper → heal, history/undo, status.
2. [Using NUPM wrong way](https://youtu.be/YPLr88nfEQo) — typos, troll mode, and real-history jokes (deadpan, fast cuts).
3. [Speedrun](https://youtu.be/2Bcj2riovYg) — fresh VM to verified project, any%, no backup. Post your time.

More on the [Invarisum YouTube channel](https://www.youtube.com/channel/UCoTkD_IypuR42tL2a1QYJBg).

## The 30-second win

```bash
nupm setup              # fresh PC → finds what's missing, asks, installs it, fixes PATH
nupm dev-tools --yes    # llama.cpp + Rust toolchain, parallel downloads with progress + ETA
nupm i uv               # done — one cache for every package, runtime, model, and tool after this
```

`nupm setup` probes Python, git, curl, pip, CMake, Node, Go, uv, and Cargo,
shows the exact fix for each gap, and installs **only with your approval**
(`--dry-run` prints the plan; `--simulate-fresh` previews a blank machine).
`nupm dev-tools` adds the latest llama.cpp plus Rust (cargo, clippy, rust-std,
rust-docs); `--offline` reuses the local component cache with no network.
Everything after that lands in one content-addressed cache
(`~/.novium/pkg`, shared across projects).

## Install — one command per OS

**Windows (PowerShell):**
```powershell
iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.ps1 | iex
```

**Linux:**
```bash
curl -fsSL https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/install.sh | bash
```

Or with the package manager you already use — `apt`, `brew`, `choco`, RPM,
Arch, pip and `nupm-setup.exe` are all published per release:
see **[docs/INSTALL.md](docs/INSTALL.md)**.

Script installers locate Python 3.10+ automatically. Reopen your terminal,
then verify and take the win above:

```bash
nupm --version
nupm quickstart
```

<details>
<summary>Windows alternatives &amp; troubleshooting — setup EXE, install.bat, execution policy, SmartScreen</summary>

**`nupm-setup.exe`** (from the latest release, double-click) installs into
`%LOCALAPPDATA%\Novium\NUPM`, puts `nupm.exe`/`novium.exe` in
`%LOCALAPPDATA%\Novium\bin`, updates your user PATH, and bundles its own
Python. It's unsigned, so SmartScreen shows **"unknown publisher"** — click
**More info → Run anyway** (the one-liner above avoids the EXE entirely), or
verify it first against `SHA256SUMS` in the release.

**`install.bat`** is a double-clickable alternative. If you downloaded
`install.ps1`, don't double-click it (opens Notepad) — right-click →
**Run with PowerShell**, or use the one-liner above. Blocked by execution
policy? `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`.
Full notes: [docs/WINDOWS.md](docs/WINDOWS.md).

</details>

From a source checkout instead: `pip install -e .` or `python novium-upm.py <command>`.

## Everyday commands

| Command | What it does |
|---------|--------------|
| `nupm i` | Sync/resolve dependencies → `novium.lock.json` |
| `nupm b` | Auto-sync deps → build |
| `nupm r` | Auto-sync → build if needed → launch |
| `nupm t` | Run declared or auto-detected tests |
| `nupm up` | Bump deps to newest compatible versions |
| `nupm uninstall <pkg>` | Remove a package from the project store + lockfile (`--dry-run` previews) |
| `nupm h` | Security & consistency hardening gate |
| `nupm quests` | Today's 3 daily quests, your streak, level + EXP bar, achievements (`--achievements`, `--json`) |
| `nupm next` | Print the single best next command for this project — copy, paste, go |
| `nupm fun` | The fun family: `fun joke`, `fun bored`, fortune, dadjoke, timers… (`nupm joke` / `nupm bored` still work as aliases) |
| `nupm holiday` | This week's holiday special — every US federal holiday, Lunar New Year, Easter & more (`--list`, `--json`) |
| `nupm bored` | A random offline micro-quest/trivia/stretch break — no network, ever |

Each auto-syncs first when the manifest changed — and build/run/test tasks are
auto-detected from `package.json`, Makefiles, Cargo, Go, CMake, and Python
projects, so most need no configuration. **Every command accepts `--dry-run`**,
and the agent-facing commands (`search`, `install`, `list`, `uninstall`,
`status`, `code`, …) accept `--json`.

## When something goes wrong: error codes + one-command undo

Every failure prints a code, a one-line inspection, a **fix route** (the
small recovery that always works), and a link to the full catalog:

```
code 2-04: checksum mismatch
  inspection: downloaded artifact hash does not match the recorded SHA-256
  fix route:  nupm i --reinstall <pkg>   (re-downloads and re-verifies)
  reference:  https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-04
```

- `nupm code <X-XX>` explains any code in the terminal (`--list`, `--json`).
  Categories: `0` success/info · `1` nupm core · `2` install · `3` network ·
  `4` build/test · `5` other — 74 codes, each with its fix route.
- **`nupm log [file]`** shows what NUPM changed; **`nupm restore <file>`**
  puts it back — installs, cleans, edits, even deletions. Restores are
  themselves snapshotted, so undoing an undo always works.
- Full catalog: [docs/error_codes.md](docs/error_codes.md).

## Daily quests, streaks & achievements — the habit loop

Using NUPM a little every day goes somewhere:

- **`nupm quests`** deals 3 deterministic micro-quests a day (preview something,
  hear 3 jokes, search twice…) with progress, your day streak, and achievement
  summary. Completing quests and unlocking achievements (First Steps → Century,
  Package Rookie → Joke Connoisseur → Week of Wonders) prints an unlock toast
  in your terminal the moment it happens.
- **EXP & levels:** every tracked command earns **1 EXP**; **20 EXP = 1 level**.
  `nupm quests` shows your level with a progress bar (`Level 2 … 7/20 EXP to
  level 3`), and Rising Star / Living Legend achievements wait at levels 5 and 10.
- **Offline & bored?** `nupm bored` deals a random no-network micro-quest,
  trivia bit, or stretch break — and earns EXP like everything else.
- **One fun family:** `joke`, `bored`, and every `fun` toy now live under
  `nupm fun` (`nupm fun joke`, `nupm fun bored`, `nupm fun fortune`, …) with
  `nupm fun` listing the whole family. The top-level `nupm joke` / `nupm bored`
  forms keep working as aliases, and family routes feed the same quests/EXP.
- **Holiday weeks:** during the week of every US federal holiday — plus Lunar
  New Year (2024–2035), Easter, Valentine's Day, Mother's Day, Children's Day,
  April Fools', August Fools', Computex, and Halloween — the whole terminal
  recolours to that holiday's palette with its greeting in banners and the
  picker (snow included at Christmas). `nupm holiday` runs that holiday's
  special, `nupm holiday christmas` tells you exactly when its week
  starts/ends when it's locked, and `nupm holiday --list` shows every date.
  Preview any date with `NOVIUM_HOLIDAY_DATE=2026-12-25`; opt out with
  `NOVIUM_NO_HOLIDAY=1`.
- **Mariah watch:** all November the banner/picker/`nupm holiday` announce
  “Mariah Carey is starting to thaw...” — and all December, “Mariah Carey has
  fully thawed!” It is legally Christmas now.
- **`nupm next`** answers “what now?” in one word: it prints the single best
  next command for the project in front of you (`nupm setup --dry-run` on a
  bare folder, `nupm i` with no lockfile, `nupm status` on drift…). Copy, paste, go.
- Progress lives in `~/.novium/quests.json`, records only successful commands,
  never runs under `--json`/`--quiet`, and opts out completely with
  `NOVIUM_NO_QUESTS=1`. `nupm quests --achievements` lists every milestone.

## How it works

- **Manifest** (`novium.json`) declares a project across 8 domains: `lang`,
  `cabi`, `model`, `dataset`, `crate`, `python`, `skill`, `hardware`.
- **Unified cache** (`~/.novium/pkg`) is the single content-addressed store: every
  `nupm i` installs into this shared cache, and `novium.json` references
  packages by hash from the cache, so reinstalls are instant and identical
  across projects.
- **Agent skills install + activate:** the bundled registry ships
  `novium_agent_skill` (`kind: skill`). `nupm install novium_agent_skill` puts
  it in `.novium/skills/` and runs its declared `ecosystem.nupm.install` step,
  which mirrors the operator skill into the project's agent files and memory
  store; `mcp` skills still register in `.novium/mcp_registry.json`.
- **Lockfile** (`novium.lock.json`) pins resolution deterministically —
  content-hashed, byte-reproducible, no timestamps.
- **One global cache** (`~/.novium/pkg`) stores each package once and links it
  into every project that uses it.
- **Hosted registry by default:** `nupm search` and `nupm install` work with
  zero configuration against the static registry published via GitHub Pages
  (`https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json`);
  bare `nupm search` lists every package, category filters narrow it
  (`--browser`, `--lang`, `--editor`, `--media`, `--dev`, `--runtime`,
  `--terminal`), and `nupm i blender` resolves to
  `BlenderFoundation.Blender` automatically.
- **Supply-chain safe by default:** SHA-256-verified downloads, optional
  Ed25519-signed indexes, ZipSlip-safe extraction, atomic writes, SBOM export.
  Details: [docs/SECURITY.md](docs/SECURITY.md).

## The registry: 1,000+ real packages

The official registry ships 1,000+ winget packages installable **through
NUPM's own download pipeline** (direct URL + SHA-256 — no winget CLI needed),
including browsers (Chrome, Firefox, Safari, Opera, Vivaldi), runtimes
(Python 3.10–3.13, Node.js, Java 8/17/21, Go, Rust), dev tools (Git, VS Code,
JetBrains, Postman, Docker Desktop), media (Spotify, VLC, Blender), security
(Wireshark, Nmap, Bitwarden), and system tools (PowerToys, Windows Terminal,
PuTTY, WinSCP). Prefer the winget CLI? `nupm i --via winget <id>` (alias
`--thru`) delegates to it explicitly.

## For agents & headless use

- **Everything machine-readable:** `search --json`, `install --dry-run --json`
  (full plan), `list/tree/why/verify/status/doctor/uninstall --json`, and
  `{"error": …, "code": "X-XX"}` envelopes on failures.
- **CLI-first, no GUI, zero runtime dependencies** — ideal for containers,
  runners and CI; `--non-interactive` never prompts.
- **Preview-by-default mode:** `nupm config set dry_run true` (or
  `NOVIUM_DRY_RUN=1`) turns every mutating command into a plan-only run.
- **One command per OS** — fresh PC to working environment in one line.

## Why NUPM

### For developers who care about engineering quality
- **100% statement + branch coverage** — every statement and branch in `nupm/`
  is exercised by the test suite, measured on the combined
  Linux/Windows CI gate (`fail_under = 100`); the macOS workflow is
  `workflow_dispatch`-only after hosted arm64 capacity failures.
- **2,800+ tests** plus a ruthless-tier stress run (fuzzing, payload sweep,
  chaos, property checks) from the Novium Test Framework.
- **Deterministic lockfiles** — content-hashed, byte-reproducible.
- **Typing and linting enforced** — `ruff` and `mypy` clean in CI.
- **VERSIONINFO embedded** — Windows EXEs carry FileVersion, CompanyName and
  product metadata.
- **No telemetry** — nothing is collected or sent. Ever.

### For teams that care about cross-platform parity
- **Tested on Windows 11 x86_64, Windows ARM64, Windows Server 2022, Ubuntu
  22.04 + latest, Fedora 44 ARM64 (QEMU), Arch Linux ARM (QEMU)** — full suite
  on every target.
- **macOS** — `macos-latest` CI runs the full suite per push.
- **Same suite everywhere** — the same pytest suite runs on every platform;
  no "it works on my machine" gaps.

## Platform, privacy & license

| Platform | Status |
|----------|--------|
| Windows 11 (x86_64) | Fully tested |
| Ubuntu Linux | Fully tested |
| Fedora Linux (ARM64, QEMU) | Fully tested (full suite) |
| Arch Linux (ARM64, QEMU) | Fully tested (full suite) |
| Windows ARM64 | CI-tested (native `windows-11-arm` runner, full suite) |
| Windows Server 2022 | CI-tested (pre-11 generation) |
| macOS (ARM64) | CI-tested (full suite per push) |

**Telemetry: none.** Nothing is ever collected or sent. **License:** Apache-2.0
— see [LICENSE](LICENSE) / [NOTICE](NOTICE).

## Health, history & housekeeping

| Command | What it does |
|---------|--------------|
| `nupm status` | One-glance project + machine dashboard (`--json`) |
| `nupm doctor` | Check cache, registry, toolchains, PATH, shell integration |
| `nupm log [file]` | What NUPM changed — per file or the recent global tail |
| `nupm restore <file>` | Undo: installs, cleans, edits, even deletions |
| `nupm code <X-XX>` | Explain any error/success code in the terminal |
| `nupm cache du --top 10` | What's eating your disk; `cache gc` reclaims it |
| `nupm benchmark` | Startup/latency medians and install throughput → ETA |

Everything else (`setup` options, `dev-tools`, `share`, the `novium` family,
runtimes, flags, config, env vars) is in the
**[full command reference](COMMANDS.md)**.

## Hack on it

```bash
python -m pytest tests -q
python -m ruff check . && python -m mypy nupm
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/INSTALL.md](docs/INSTALL.md), [docs/error_codes.md](docs/error_codes.md),
the [roadmap](docs/ROADMAP.md), and the [changelog](CHANGELOG.md).
