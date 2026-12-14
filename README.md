<p align="center"><img src="docs/assets/logo-nupm-512.png" width="170" alt="NUPM logo — a package hexagon whose progress bar turns into a snake reaching a success button"></p>

# Novium Universal Package Manager (NUPM)

[![CI](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml/badge.svg)](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20Linux-lightgrey.svg)](#platform-privacy--license)
[![App release](https://img.shields.io/badge/App%20release-X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum/status/2132014693254611197)
[![Project](https://img.shields.io/badge/Project-%40Invarisum%20on%20X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum)

**One command turns a blank PC into a working development + local-AI machine.
One shared cache then manages every package, runtime, model, and tool across
all your projects — on Windows and Linux.**

> **v1.4-b2 is beta.** APIs, manifest/lockfile formats, and output may still
> change before 1.4.0 stable. Back up `novium.json` / `novium.lock.json` and
> see [Known issues](docs/KNOWN-ISSUES.md).

![NUPM terminal demo](docs/assets/nupm-demo.gif)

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
rust-docs). Everything after that lands in one content-addressed cache
(`~/.novium/pkg`, shared across projects).

## Install — one command per OS

**Linux:**
```bash
curl -fsSL https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/download/v1.4-b2/install.sh | bash
```

**Windows (PowerShell):**
```powershell
iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/download/v1.4-b2/install.ps1 | iex
```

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
**More info → Run anyway** (the one-liner above avoids the EXE entirely).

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
| `nupm h` | Security & consistency hardening gate |

Each auto-syncs first when the manifest changed — and build/run/test tasks are
auto-detected from `package.json`, Makefiles, Cargo, Go, CMake, and Python
projects, so most need no configuration. Everything else (`setup` options,
`dev-tools`, `doctor`, `share`, `benchmark`, `fun`, runtimes, the `novium`
family, flags, config, env vars) is in the **[full command reference](COMMANDS.md)**.

## How it works

- **Manifest** (`novium.json`) declares a project across 8 domains: `lang`,
  `cabi`, `model`, `dataset`, `crate`, `python`, `skill`, `hardware`.
- **Lockfile** (`novium.lock.json`) pins resolution deterministically —
  content-hashed, byte-reproducible, no timestamps.
- **One global cache** (`~/.novium/pkg`) stores each package once and links it
  into every project that uses it.
- **Supply-chain safe by default:** SHA-256-verified downloads, optional
  Ed25519-signed indexes, ZipSlip-safe extraction, atomic writes, SBOM export.
  Details: [docs/SECURITY.md](docs/SECURITY.md).

## Platform, privacy & license

| Platform | Status |
|----------|--------|
| Windows 11 (x86_64) | Fully tested |
| Ubuntu Linux (x86_64) | Tested (WSL + CI); some paths less exercised |
| macOS | In progress — not yet supported |

**Telemetry: none.** Nothing is ever collected or sent. **License:** Apache-2.0
— see [LICENSE](LICENSE) / [NOTICE](NOTICE).

## Hack on it

```bash
python -m pytest tests -q
python -m ruff check . && python -m mypy nupm
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
the [roadmap](docs/ROADMAP.md), and the [changelog](CHANGELOG.md).
