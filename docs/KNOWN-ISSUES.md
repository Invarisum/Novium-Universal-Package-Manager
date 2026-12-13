# Known issues & incomplete areas (v1.4 beta)

Everything known to be failing, partial, or not yet verified, collected for
the 1.4.0b2 beta. Platform baseline: **Windows 11 fully tested; Ubuntu
tested but not 100% fully tested; macOS not supported yet (in progress).**

## Platform gaps

- **macOS: unsupported.** The POSIX installers are written portably and
  macOS support is in progress, but macOS is not tested at all. Treat it as
  unsupported until a tested macOS path exists.
- **Ubuntu: partial.** Core flows are verified on Ubuntu (WSL) and in CI,
  but distro variance, non-WSL interactive shells, and less-common
  toolchains are less exercised than on Windows 11.
- **Windows before 11 / ARM64:** not specifically tested.

## Installation edges

- The winget-based Python install path in `install.ps1` has not been
  exercised in Windows Sandbox (it needs the winget store); the setup EXE
  and self-contained-EXE fallbacks are sandbox-verified.
- Machine-wide (`--global`) installs need interactive UAC elevation. The
  paths are code-reviewed and unit-tested, but elevation itself cannot be
  automated in CI.
- Unsigned PyInstaller executables trigger SmartScreen "unknown publisher"
  (expected; see [WINDOWS.md](WINDOWS.md)).
- GitHub's `/latest` release endpoint has no target until 1.4.0 stable
  (older tags/releases were retired). The installers resolve the newest
  release or a pinned tag (`NOVIUM_RELEASE_TAG`), and published docs use
  pinned URLs, so first-run installs are unaffected.

## Feature completeness

- `nupm dev-tools` downloads live toolchains (llama.cpp, Rust components):
  online-only; air-gapped installs are untested.
- `serve` / `share`: tested on a local network only; no NAT or firewall
  traversal support.
- `nupm index`: translates upstream PyPI/crates.io metadata on a
  best-effort basis; unusual upstream shapes may not translate.
- No public package ecosystem/index yet: local or embedded registries plus
  upstream index translation only (see also
  [GAP_ANALYSIS.md](GAP_ANALYSIS.md), still-open items).
- Test coverage is uneven outside the recently hardened modules
  (components 99%, onboard 86% after the beta hardening pass; cli, daemon
  and troll still lag). The suite-wide CI floor is 95% and rises as
  coverage passes are added (tracked in GAP_ANALYSIS.md).

## Known benign noises

- `nupm r` inside this repository checkout fails with
  `unknown command 'novium_upm'` because the repo's own manifest declares
  an entry module that does not exist in the checkout. Pre-existing repo
  layout, identical from source; not a shipped defect.
- PyInstaller onefile `_MEI` extraction directories may linger in `%TEMP%`
  until reboot when a daemon child process is still alive.
