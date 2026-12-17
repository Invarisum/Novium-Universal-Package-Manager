<p align="center"><img src="docs/assets/logo-nupm.gif" width="190" alt="NUPM logo — a package hexagon whose progress bar turns into a snake reaching a success button"></p>

# Novium Universal Package Manager (NUPM)

[![CI](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml/badge.svg)](https://github.com/Invarisum/Novium-Universal-Package-Manager/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#platform-privacy--license)
[![App release](https://img.shields.io/badge/App%20release-X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum/status/2132014693254611197)
[![Project](https://img.shields.io/badge/Project-%40Invarisum%20on%20X-black.svg?logo=x&logoColor=white)](https://x.com/Invarisum)

**Turn a fresh Windows or Linux PC into a ready-to-code, local-AI development
machine — and reuse one cache across projects.**

> **v1.4-b3 is beta.** APIs, manifest/lockfile formats, and output may still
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
rust-docs); `--offline` reuses the local component cache with no network.
Everything after that lands in one content-addressed cache
(`~/.novium/pkg`, shared across projects). A hosted static registry is
published via GitHub Pages — `https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json` —
usable with `nupm --registry <url> search`.

## Install — one command per OS

**Linux:**
```bash
curl -fsSL https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/download/v1.4-b3/install.sh | bash
```

**Windows (PowerShell):**
```powershell
iwr -useb https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/download/v1.4-b3/install.ps1 | iex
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
| `nupm uninstall <pkg>` | Remove a package from the project store + lockfile (`--dry-run` previews) |
| `nupm h` | Security & consistency hardening gate |

Each auto-syncs first when the manifest changed — and build/run/test tasks are
auto-detected from `package.json`, Makefiles, Cargo, Go, CMake, and Python
projects, so most need no configuration. **Every command accepts `--dry-run`**
(mutating ones preview exactly what they would change) and the agent-facing
commands (`search`, `install`, `list`, `uninstall`, …) accept `--json` for
machine-readable output. Everything else (`setup` options,
`dev-tools`, `doctor`, `share`, `benchmark`, `fun`, runtimes, the `novium`
family, flags, config, env vars) is in the **[full command reference](COMMANDS.md)**.

## Install with your native package manager

`apt`, `brew`, `choco`, RPM and Arch packages are published with every
release — no `curl | bash` needed:

```bash
sudo apt install ./nupm_<version>_all.deb          # Debian/Ubuntu
brew install --formula ./nupm.rb                   # macOS/Linux (formula URL+SHA-256 filled in)
choco install nupm -s . -y                         # Windows (uses nupm-setup.exe, SHA-256-verified)
```

See **[docs/INSTALL.md](docs/INSTALL.md)** for every channel and for
uninstalling (`nupm uninstall <pkg>` for project packages;
`nupm-setup.exe --uninstall` / `install.ps1 -Uninstall` / your package
manager's remove for NUPM itself).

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
| Ubuntu Linux | Fully tested |
| Fedora Linux (ARM64, QEMU) | Fully tested (full suite) |
| Arch Linux (ARM64, QEMU) | Fully tested (full suite) |
| Windows ARM64 | CI-tested (native `windows-11-arm` runner, full suite) |
| Windows Server 2022 | CI-tested (pre-11 generation) |
| macOS (ARM64) | Coverage only — included in the combined 100% coverage measurement; not fully tested |

**Telemetry: none.** Nothing is ever collected or sent. **License:** Apache-2.0
— see [LICENSE](LICENSE) / [NOTICE](NOTICE).

## Why NUPM

### For developers who care about engineering quality
- **100% statement + branch coverage** — every statement and branch in `nupm/` is exercised by the test suite, measured via combined multi-platform CI (Linux, Windows, macOS).
- **Deterministic lockfiles** — `novium.lock.json` is content-hashed and byte-reproducible; no timestamps, no drift.
- **Typing and linting enforced** — `ruff` and `mypy` run in CI; Python is typed and linted.
- **VERSIONINFO embedded** — Windows EXEs carry FileVersion, CompanyName, and product metadata; SmartScreen context is explicit.
- **No telemetry** — nothing is collected or sent. Ever.

### For developers who build with AI agents and headless tooling
- **Registry is just JSON over HTTP** — `registry.json` on GitHub Pages. Any agent or script can fetch it with no auth, no API key, no SDK.
- **CLI-first, no GUI** — `nupm i <package>` from a shell script; every operation is scriptable and scriptable-friendly.
- **Headless by design** — no GUI dependencies; ideal for containers, runners, and CI.
- **Dev tools ready out of the box** — Playwright, Puppeteer, Chromium, Node, Python, Rust, Go — one command to install anything an AI agent needs to browse, scrape, or build.
- **One command per OS** — `curl | bash` or `iwr | iex`; fresh PC to working environment in one line.

### For teams that care about cross-platform parity
- **Tested on Windows 11 x86_64, Windows ARM64, Windows Server 2022, Ubuntu 22.04, Ubuntu latest, Fedora 44 ARM64 (QEMU), Arch Linux ARM (QEMU)** — full suite on every target.
- **macOS coverage** — included in the combined 100% coverage measurement via `macos-latest` CI.
- **Same suite everywhere** — the same pytest suite runs on every platform; no "it works on my machine" gaps.

## Official registry (static, static-hosted)

**`https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json`**

A static GitHub Pages registry — no account required to read, no API key, no hosted account to moderate. Any agent or script can `curl` it and install. This is the registry `nupm --registry https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json` points to by default for `search` and `install`.

Registered packages include browsers (Chrome, Firefox, Safari, Opera, Vivaldi), runtimes (Python 3.10–3.13, Node.js, Java 8/17/21, Go, Rust), dev tools (Git, VS Code, JetBrains tools, Postman, Docker Desktop), media (Spotify, VLC, Blender), security (Wireshark, Nmap, Bitwarden), and system tools (PowerToys, Windows Terminal, PuTTY, WinSCP).

See `nupm --registry https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json search` for the full list.

## Hack on it

```bash
python -m pytest tests -q
python -m ruff check . && python -m mypy nupm
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
the [roadmap](docs/ROADMAP.md), and the [changelog](CHANGELOG.md).
