# Known issues & incomplete areas (v1.4 beta)

Everything known to be failing, partial, or not yet verified, collected for
the 1.4.0b3 beta. Platform baseline: **Windows 11 fully tested; Ubuntu and
macOS CI-tested (see below) but exercised less than Windows 11.** macOS
evidence: run `49489499025` green on all of 3.10–3.13 (unit + e2e + lint +
mypy + coverage + lock + harden), 2026-12-15, via PR #8.

## Fixed in the known-issues pass

- **`nupm r` inside this repository** no longer fails with
  `unknown command 'novium_upm'`. Python entry resolution now honors a
  declared `entry`/`main`/`module`, conventional script names, a
  `<project-name>.py` file (`novium_upm` -> `novium-upm.py`), and package
  `__main__.py` files, and reports a clear "no runnable entry point" error
  instead of inventing `python -m <manifest-name>` for a module that does
  not exist.
- **macOS paths:** Rust/llama.cpp asset selection now uses the real CPU
  (Intel Macs no longer get Apple-Silicon binaries), wheel selection
  includes `macosx_*_universal2` tags, the Homebrew formula maps each
  command to its real entry script, a `ci-macos.yml` workflow runs the full
  suite on `macos-latest`, and the release workflow builds a
  platform-tagged `darwin-<arch>` tarball on a macOS runner.
- **ARM64:** host-arch detection honors `PROCESSOR_ARCHITEW6432` (native
  arch under x86 emulation on ARM64 Windows); uv/python-embed download URLs
  use `aarch64`/`amd64`/`arm64` asset names; Rust targets cover
  `aarch64-unknown-linux-gnu` and `x86_64-apple-darwin`;
  `install.ps1` downloads the arm64 embeddable Python on ARM64 Windows.
- **Ubuntu variance:** CI now runs `ubuntu-latest` *and* `ubuntu-22.04`;
  `install.sh` falls back to Python's urllib when neither curl nor wget
  exists (minimal distro images).
- **winget Python install (`install.ps1`):** exit code is captured before
  the heartbeat cleanup can overwrite `$LASTEXITCODE`, PATH is refreshed
  from both Machine and User scopes, and Python registration is polled for
  a few seconds (winget's `py`/PATH registration can lag its exit code).
- **Elevation (`--global`):** the Windows `runas` path now launches the
  target command itself (`winget`, `choco`, ...) with proper quoting
  instead of launching `sys.executable` with the command as a script name.
- **GitHub `/latest`:** installers and the `setup-nupm` GitHub Action
  resolve the newest release from the releases list (newest-first) and
  only fall back to `/latest`; pinned-tag installs (`NOVIUM_RELEASE_TAG`)
  are unaffected.
- **`nupm dev-tools` offline:** component archives already in the local
  cache are reused (integrity-checked) with no network; `--offline` /
  `NOVIUM_OFFLINE=1` fails fast with a clear per-component error on a cache
  miss, and llama.cpp resolution skips the GitHub API entirely offline.
- **`serve` / `share` behind NAT:** `--upnp` creates a best-effort UPnP
  port mapping (1 h lease, removed on shutdown) and prints the public URL;
  routers without UPnP fall back to LAN-only serving with instructions.
- **`nupm index` unusual upstream shapes:** malformed PyPI/crates.io
  documents now fail with a typed `IndexClientError` or degrade per-field
  (non-dict `info`/`digests`, string `requires_dist`, yanked-by-string,
  parenthesized PEP 508 constraints, `==1.2.*` prefix ranges, crates.io
  target-triple filtering, relative `dl_path` joins) instead of crashing.
- **PyInstaller `_MEI` leftovers:** the daemon now exits after
  `NOVIUM_DAEMON_IDLE_SECONDS` of inactivity (default 900 s, `0` disables)
  and stale `_MEI*` extraction dirs older than a day are swept on daemon
  start/stop, so they no longer linger until reboot whenever a daemon
  child is alive.
- **Windows EXE identity:** builds now embed a per-executable
  `VERSIONINFO` resource (company/product/file version) via
  `--version-file`, as `WINDOWS.md` always required.
- **Test coverage:** 100% statements and 100% branches when the per-job
  coverage data from Linux, Windows and macOS CI is merged (each job
  uploads its `.coverage` artifact; `coverage combine` with a `[paths]`
  prefix mapping unifies the runner-specific file paths). A single
  platform run cannot reach 100% branches because of platform-exclusive
  edges, so the per-job CI floor in `pyproject.toml` stays at 95%.

## Remaining — external blockers (cannot be closed by code alone)

- **SmartScreen "unknown publisher":** eliminating it requires a paid
  EV/OV code-signing certificate. The release workflow already signs when
  `NOVIUM_CODESIGN_PFX`/`NOVIUM_CODESIGN_PASSWORD` secrets are set
  (`scripts/sign_windows_exes.ps1`). **Decision (2026-12-15): accept the
  warning** — the source-first one-liner installer remains the hero path
  (see [WINDOWS.md](WINDOWS.md)); signing can be enabled later by setting
  the secrets, no code change needed.
- **GitHub `/latest` endpoint:** GitHub only creates it after the first
  stable (non-prerelease) release. **Decision (2026-12-15): stay on the
  prerelease train** — v1.4-b3 is a prerelease by design, so `/latest`
  intentionally remains absent; the installers resolve the newest release
  from the releases list and published docs use pinned tag URLs.
- **Public registry:** a static registry is now published via GitHub Pages
  (`.github/workflows/pages.yml` + `scripts/publish_pages_registry.py`):
  `https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json`.
  A full hosted ecosystem (accounts, uploads, moderation) still needs
  hosting/operations outside this repo; local/embedded registries plus
  upstream index translation (`nupm index`) remain available regardless.
- **Native-hardware breadth:** macOS (`macos-latest`), Ubuntu (22.04 +
  latest), **Windows ARM64 (`windows-11-arm`, native)**, **Windows
  Server 2022 (`windows-2022`, pre-11 generation)**, Fedora 44 ARM64
  (QEMU full suite: 2520 passed; the one failure is the parser-build
  <1000 ms perf budget exceeded under TCG emulation at 1149 ms), and
  Arch Linux ARM (QEMU full suite: 2521 passed, 0 failed) are all
  executed at the same suite level as the Windows 11 build. **Decision (2026-12-15): macOS under QEMU is not pursued** —
  there is no legitimate downloadable macOS installer image for QEMU
  (Apple restricts macOS virtualization to Apple hardware); native
  `macos-latest` CI is the accepted macOS coverage. What remains less
  exercised is physical-device variance beyond hosted runners/QEMU
  (literal pre-11 client Windows hardware, non-WSL interactive shells).
- **Interactive elevation:** real UAC/`sudo` prompts are inherently
  interactive and cannot run in CI; the paths are unit-tested with fake
  elevation APIs.
- **Hard NAT cases:** UPnP covers the common home-router case; double-NAT
  / CGNAT networks still need an external tunnel or relay, which is out
  of scope for the stdlib-only share/serve servers.
- **Unsigned PyInstaller EXEs** may still trigger Defender heuristics on
  some machines; with the embedded VERSIONINFO and optional signing the
  remaining exposure is the missing certificate (above).
