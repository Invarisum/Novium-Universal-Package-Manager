# Known issues & incomplete areas (v1.4)

> *(listed here so we can pretend we're organized)*

<!-- if it's not on this list, it's a feature now -->

> Status: the stable v1.4 tag ships today; the items below are the honest
> leftovers, none of which block the release.

Everything known to be failing, partial, or not yet verified, collected
through the v1.4 stable release. Platform baseline: **Windows 11 fully tested; Ubuntu and
Windows CI-tested on every push.** The macOS workflow is `workflow_dispatch`-only
after hosted arm64 capacity failures; historical macOS
evidence: run `49489499025` green on all of 3.10–3.13 (unit + e2e + lint +
mypy + coverage + lock + harden), 2026-12-15, via PR #8.

## Fixed in the friction-point pass (2026-12-17)

- **Native package managers:** every release now ships `brew install --formula
  ./nupm.rb` (formula generated with the real release-tarball URL + SHA-256),
  a Chocolatey `nupm.<version>.nupkg` (built by
  `scripts/build_chocolatey_package.py` in the release workflow; installs the
  released `nupm-setup.exe` silently, uninstall runs its own `--uninstall`),
  plus the existing Debian `.deb`, RPM spec and Arch `PKGBUILD`. Exact
  commands per channel: [INSTALL.md](INSTALL.md).
- **No PATH restart:** `nupm-setup.exe` and `install.ps1` copy launchers into
  already-on-PATH directories and only ask the user to reopen a terminal when
  `nupm` is genuinely not resolvable yet (the summary says "ready to run
  right now" otherwise).
- **`nupm uninstall <pkg>`:** documented in the README everyday-commands
  table; supports `--dry-run` (preview without touching store/lockfile) and
  `--json` (`{ok, action, package, kind, version, removed}`).
- **`--dry-run` on every command:** the parser guarantees every subcommand
  accepts it (root-level `nupm --dry-run <cmd>` works too, including on
  Python 3.13 where subparser defaults changed); all mutating commands print
  a `[dry-run] would …` plan and change nothing.
- **Machine-readable agent output:** `nupm search --json`,
  `nupm install --dry-run --json` (plan JSON), `nupm list --json` and
  `nupm uninstall --json` verified end-to-end on the real CLI.
- **Verification material for the unsigned EXE:** `SHA256SUMS` now covers
  `nupm-setup.exe` (it previously omitted exactly the file users are told to
  verify), `install.sh`, unix and Chocolatey artifacts; the winget
  manifest's `InstallerSha256` was verified byte-for-byte against the
  released `v1.4` `nupm-setup.exe`.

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
  coverage data from Linux and Windows CI is merged (each job
  uploads its `.coverage` artifact; `coverage combine` with a `[paths]`
  prefix mapping unifies the runner-specific file paths). This merge is
  now automated: `.github/workflows/coverage-combined.yml` runs on every
  platform-workflow completion, downloads the artifacts for that commit
  once both platforms have succeeded, and gates the combined
  report at 100% (`scripts/combine_ci_coverage.py`). A single platform
  run cannot reach 100% branches because of platform-exclusive edges,
  so the per-job CI floor in `pyproject.toml` stays at 95%.
- **Install correction with URL dependencies:** retrying resolution
  after a typo correction re-parsed every manifest dependency as a
  version constraint, so a URL dependency raised `ManifestError`
  instead of failing cleanly. The retry now filters URL specs (already
  installed) exactly like the main flow.
- **Remote registry publishing:** `nupm publish --url <server>` uploads
  the `.nupkg` and rewritten index to a token-authenticated
  `nupm share serve --allow-upload` server (index last, relative URLs);
  `NOVIUM_REGISTRY_TOKEN` now sends both `Authorization: Bearer` and
  the share server's `X-Nupm-Token` header, so one token covers publish
  and consumption. See the remaining hosted-operation items below.
- **Parser perf budget on emulated hosts:** the <1000 ms parser-build
  assertion now scales by a measured CPU-calibration factor (and takes
  the best of three builds), so QEMU/TCG guests no longer fail it while
  native CI keeps the tight budget.

## Remaining — external blockers (cannot be closed by code alone)

- **SmartScreen "unknown publisher":** eliminating it requires a paid
  EV/OV code-signing certificate. The release workflow already signs when
  `NOVIUM_CODESIGN_PFX`/`NOVIUM_CODESIGN_PASSWORD` secrets are set
  (`scripts/sign_windows_exes.ps1`), and Azure Trusted Signing is wired
  in as an opt-in (repository variable `NOVIUM_TRUSTED_SIGNING=true`
  plus `NOVIUM_AZURE_*` secrets; `signtool` + `Azure.CodeSigning.Dlib`).
  **Decision (2026-12-15): accept the warning until signing is provisioned** — the
  source-first one-liner installer remains the hero path
  (see [WINDOWS.md](WINDOWS.md)). Remaining step is purely account-side:
  create a Trusted Signing account / buy a certificate and set the
  secrets; no code change needed. Until then, users can verify
  `nupm-setup.exe` against `SHA256SUMS` (which now includes it) or install
  via the winget manifest (`winget/nupm/1.4.0.yaml`), whose `InstallerSha256`
  matches the released `v1.4` EXE exactly (verified 2026-12-18).
- **GitHub `/latest` endpoint:** ~~GitHub only creates it after the first
  stable (non-prerelease) release, so during the beta train `/latest` was
  absent and the installers resolved the newest release from the releases
  list.~~ **Resolved 2026-12-18:** the stable `v1.4` release creates
  `/latest`, and published docs use `releases/latest/download/...` URLs;
  pinned-tag installs (`NOVIUM_RELEASE_TAG`) remain supported.
- **Public registry:** a static registry is now published via GitHub Pages
  (`.github/workflows/pages.yml` + `scripts/publish_pages_registry.py`):
  `https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json`.
  Self-hosted publishing is covered in-repo (`nupm publish --url` to a
  token-authenticated share server, index uploaded last with relative
  URLs). What still needs hosting/operations outside this repo: an
  operated endpoint, per-user accounts/identity (the server model is a
  single shared upload token), and a moderation workflow. Local/
  embedded registries plus upstream index translation (`nupm index`)
  remain available regardless.
- **Native-hardware breadth:** macOS (`macos-latest`), Ubuntu (22.04 +
  latest), **Windows ARM64 (`windows-11-arm`, native)**, **Windows
  Server 2022 (`windows-2022`, pre-11 generation)**, Fedora 44 ARM64
  (QEMU full suite: 2520 passed; the one failure was the parser-build
  <1000 ms perf budget under TCG emulation at 1149 ms — the budget is
  now calibration-scaled, see above), and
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
  / CGNAT networks still need an external tunnel or relay endpoint,
  which this project does not operate (and the stdlib-only share/serve
  servers have no built-in relay). Self-hosters can port-forward or
  tunnel the share port themselves.
- **Unsigned PyInstaller EXEs** may still trigger Defender heuristics on
  some machines; with the embedded VERSIONINFO and optional signing the
  remaining exposure is the missing certificate (above).
