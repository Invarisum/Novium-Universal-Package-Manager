# Changelog — Novium Universal Package Manager (NUPM)

All notable changes to the Novium Universal Package Manager are documented here.

## [Unreleased]

- **Daily quests, streaks & achievements:** `nupm quests` deals 3 deterministic
  micro-quests a day with progress, a consecutive-day streak, and 10 lifetime
  achievements (First Steps → Century); unlocks print a toast in interactive
  terminals. Progress is recorded only for successful commands, never under
  `--json`/`--quiet`, and opts out with `NOVIUM_NO_QUESTS=1`.
- **`nupm next`:** prints the single best next command for the current project
  (setup on a bare folder, install with no lockfile, status on drift).
- **EXP & levels:** every tracked command earns 1 EXP and 20 EXP make a level;
  `nupm quests` shows Level/EXP with a progress bar, with Rising Star (level 5)
  and Living Legend (level 10) achievements.
- **`nupm bored`:** a random fully-offline micro-quest/trivia/stretch-break
  activity (and a matching daily quest) for quiet, unplugged moments.
- **One fun family:** `joke`, `bored`, and all `fun` toys are unified under
  `nupm fun` (`fun joke`, `fun bored`, …); top-level `nupm joke`/`nupm bored`
  remain as aliases, and family routes earn EXP / feed quests like the aliases.
- **`nupm joke <count>` never repeats:** multi-joke runs now deal sampled
  without replacement (director-queued joke still first) and cap at the pool
  size; a new 2038/32-bit-integer joke joins the pool.
- **More holidays + Mariah watch:** Mother's Day, Children's Day, April
  Fools', August Fools', and Computex join the holiday calendar (20 total),
  and November/December banners announce Mariah Carey starting to thaw, then
  fully thawed.
- **Holiday weeks:** every US federal holiday (computed by rule) plus Lunar
  New Year (2024–2035), Easter, Valentine's Day, and Halloween now recolour
  the terminal with a seasonal palette/greeting during their week (snow at
  Christmas), and `nupm holiday [id]` unlocks that holiday's special only
  inside its week. `NOVIUM_HOLIDAY_DATE` previews a date; `NOVIUM_NO_HOLIDAY=1`
  opts out.
- **Progress redraw fix:** progress/joke lines now render at a fixed width
  (mirroring `install.ps1`), so a shorter joke can no longer leave the tail of
  a longer one overlaid on screen.

## [1.4.0] - 2026-12-18 (first stable release, tag `v1.4`)

The 1.4 line graduates to stable. Highlights since the beta train:

- **Error codes everywhere:** every failure prints an `X-XX` code (0 = success
  info, 1 = nupm core, 2 = install, 3 = network, 4 = build/test, 5 = other)
  with a one-line inspection, an always-works **fix route**, and a deep link
  into [docs/error_codes.md](docs/error_codes.md) (74 codes). JSON errors
  carry the code in `code`. Look codes up with `nupm code <X-XX>`.
- **`nupm log` / `nupm restore`:** git-like per-file history for everything
  NUPM writes (manifest, lockfile, config, gitignore, bundles, profiles,
  shell init, registrations, task trust, clean). Restores are snapshotted, so
  undoing an undo always works; deletions are tombstones.
- **Zero-config registry:** `nupm search` / `nupm install` default to the
  hosted static registry (GitHub Pages); bare `nupm search` lists every
  package, and `Publisher.Package` ids resolve from bare names
  (`nupm i blender` → `BlenderFoundation.Blender`).
- **Search category filters:** `--browser`, `--lang`, `--editor`, `--media`,
  `--dev`, `--runtime`, `--terminal` (AND across flags, OR within).
- **New commands:** `nupm code`, `nupm status`, `nupm lock explain`,
  `nupm restore`, `nupm log`.
- **Machine-readable everywhere:** `tree --json`, `why --json`,
  `verify --json`, `search --json`, `install --dry-run --json`,
  `uninstall --json`, `status --json`, `lock explain --json`.
- **Universal `--dry-run`:** accepted by every command (root-level
  `nupm --dry-run <cmd>` included); preview-by-default via
  `nupm config set dry_run true` or `NOVIUM_DRY_RUN=1`.
- **winget end to end:** 1000+ winget packages installable through NUPM's own
  download pipeline (direct URL + SHA-256), `--via/--thru winget` for the CLI
  fallback, and a Chocolatey `.nupkg` built per release alongside the
  Debian `.deb`, Homebrew formula, RPM spec and Arch `PKGBUILD`.
- **Installer:** no terminal restart needed (launchers land on an
  already-on-PATH directory; the summary only asks for a restart when
  genuinely required), `nupm git init` commits never block on GPG prompts,
  and the spawned daemon no longer pins the caller's working directory.
- **Quality floor:** 2,800+ tests, **100% statement + branch coverage**
  measured on the combined Linux/Windows/macOS CI gate, ruff + mypy clean,
  ruthless-tier stress run (pkgmanager suite + payload/security/chaos/
  propcheck, 200 fuzz iterations) all green.

## [1.4.0-b3] — 2026-12-15 (beta train, internal)

- Relicensed MIT → **Apache-2.0** (+ `NOTICE` with attribution requirements
  and third-party inventory; dependency audit shows no GPL/LGPL code).
- Installer plug-and-play fixes: PowerShell 5.1 heartbeat crash, broken
  script-mode shims, newest-release resolution (GitHub `/latest` pointed at
  v1.4-dev3 during the prerelease train), self-uninstall husk cleanup,
  `install.bat` now ships with releases.
- Picker prompt fix (no more `[y/N]` at a numeric menu; re-asks on typos,
  `q` quits) and `--json` error envelopes (no jokes in JSON mode);
  `help all --json` emits the full command list.
- Docs: beta warning, platform support matrix (Windows 11 fully tested;
  Ubuntu, macOS, Windows ARM64 and Server 2022 CI-tested; Fedora/Arch
  ARM64 QEMU-tested), telemetry statement (none), known-issues list.
- Known-issues pass (see `docs/KNOWN-ISSUES.md`): `nupm r` entry-point
  resolution (no more invented `python -m <manifest-name>`), macOS CI +
  darwin release tarball + universal2 wheel tags, ARM64 arch fixes
  (engine/components/installers), Ubuntu 22.04 CI leg + urllib fallback in
  `install.sh`, hardened winget Python install in `install.ps1`, Windows
  elevation launching the real target command, newest-release resolution
  in installers/`setup-nupm` (no `/latest` dependency), offline-capable
  `nupm dev-tools` (`--offline`, cache reuse), UPnP `--upnp` for
  `serve`/`share`, hardened `nupm index` translators, daemon idle-exit +
  stale `_MEI` sweep, VERSIONINFO embedded in Windows EXEs, and targeted
  coverage suites for `cli`/`daemon`/`troll`.
- Static public registry published via GitHub Pages
  (`scripts/publish_pages_registry.py` + `pages.yml`):
  `https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json`.
- Native CI legs for Windows ARM64 (`windows-11-arm`) and Windows Server
  2022 (pre-11 generation); Fedora 44 and Arch Linux ARM exercised under
  QEMU (171 tests each over the platform/engine/components/indexes/
  known-issues files).
- Coverage sprints (`tests/test_coverage_sprint.py`,
  `tests/test_coverage_sprint2.py`): ~90 targeted tests closing defensive
  branches across `commands`/`onboard`/`engine`/`cli`/`daemon`, plus
  removal of the lockfile's unreachable kind-conflation check. All of the
  above is included in the current **v1.4-b3** release assets.

### Python cleanup and py fallback

- `install.ps1` now detects every Python installation (`py -0p` + winget),
  shows the versions, and offers to uninstall system Pythons older than 3.14
  (3.14/3.15 are kept). Nothing is removed without approval; `-KeepOldPython`
  skips the prompt. NUPM still installs its private Python 3.13.17.
- Windows launchers now verify `py -3` actually resolves to Python 3.10+ before
  using it. A broken/empty `py` launcher falls back to `python`/`python3`
  instead of aborting.

### Component-style dev-tools installs

- New `nupm dev-tools` (aliases `nupm dev`, `nupm llama`) installs llama.cpp
  plus the Rust toolchain components (cargo, clippy, rust-docs, rust-std) with
  rustup-style output: `info:`/`warn:` lines, per-component bars with transfer
  rate and ETA, and `component installed <size>` summaries. Downloads run in
  parallel and unpack sequentially into NUPM's tool store.

### Python 3.13.17 default, progress, optional signing

- Default private/bundled Python is now **3.13.17** everywhere (installer,
  `nupm engine`, `nupm setup`, setup EXE payload and release workflow).
- `nupm engine install` now shows a live bar/percentage/ETA during download and
  a heartbeat during extraction.
- Added optional Authenticode signing (`scripts/sign_windows_exes.ps1`) driven
  by repository secrets `NOVIUM_CODESIGN_PFX` / `NOVIUM_CODESIGN_PASSWORD`.
  Without an EV certificate SmartScreen will still warn; the installer now
  explains the one-time "More info → Run anyway" step.

## [1.4.0rc14] — v1.4-rc14 — Fast commands, reliable installer, 10-minute release

All of the sections below (performance, installer UX, caching, C++ accelerator,
Defender/`py`/TLS fixes and the green test suite) ship in this release. The
release workflow now has a hard 10-minute budget and skips WiX/MSI plus the
bundled-Python download for prerelease tags.

### Defender / `py` / TLS follow-up

- **Windows Defender**: every downloaded file now has its Mark-of-the-Web
  removed (`Unblock-File`), the lean bundle and EXEs are verified against
  `SHA256SUMS`, and script shims are preferred over unsigned EXEs whenever a
  Python interpreter exists. (A SmartScreen reputation prompt can only be
  eliminated by code-signing the EXEs with an EV certificate.)
- **Python vs `py`**: `py` is now the first candidate in the installer and all
  Windows launchers; the exact `-3.X` minor is pinned from `py -0p`, shell
  profiles accept `--python "py -3.13"`, and bare `python` is only a fallback.
- **TLS/SSL**: the installer enables TLS 1.3 where available (TLS 1.2 always);
  the downloader now falls back to Windows' OS certificate store via
  `curl.exe`/PowerShell on certificate-chain errors, and honours
  `NOVIUM_INSECURE_DOWNLOAD` consistently with a loud warning.

### Follow-up hardening (all 8 remaining improvements)

- **Daemon auto-start**: `cli.main()` starts the server in the background after
  a command (never inside the daemon or when `NOVIUM_NO_AUTODAEMON=1`), and
  generated shell profiles start it once per shell — a reboot no longer means
  every command pays Python startup.
- **Checksums**: releases publish `dist/SHA256SUMS`; `install.ps1` verifies the
  lean bundle and frozen EXEs against it (opt out with `NOVIUM_NO_VERIFY=1`).
- **Heartbeat**: `nupm/progress.py::LiveProgress` redraws the bar, percent, ETA
  and a rotating joke every 2 s during a single slow package build/handler
  install or `nupm setup` step.
- **Cache correctness**: registry index cache entries record their key and can
  be invalidated by prefix after `publish_local`; the installer download cache
  is GC'd (30 days / 750 MB).
- **Native help**: `nupm --help` / `-h` is served by `nupm-fast` without Python.
- **Build portability**: `scripts/build_accelerator.py` finds MSVC through
  `vswhere` and supplies INCLUDE/LIB itself; supports `clang-cl`, `/EHsc`, `/O2`.
- **Python policy**: one-time note for Python 3.14+ (untested backends) and
  `--python "py -3.13"` now works in generated shell profiles; profiles start
  the daemon.
- **Green test suite**: fixed contradictory release-notes test, made workflow
  task tests use `sys.executable`, made the workspace test self-contained.

### Performance and installer UX

- **Sub-100 ms commands**: the native `nupm-fast` client handles `--version`,
  jokes/fun, typo correction and daemon-backed commands in ~10–25 ms; the
  PowerShell/cmd launchers prefer it and fall back to Python. The daemon stop
  protocol now really shuts the server down.
- **Lazy CLI**: building the argument parser no longer imports command handlers
  or the download stack (~200 ms -> ~25 ms). A bounded edit-distance matcher
  (`nupm.fastmatch`) replaces `difflib` for every correction path.
- **Installer**: streams HTTP downloads with a live bar/ETA/cycling jokes,
  caches downloads by URL, prefers a lean `nupm-source.zip` release asset,
  extracts with native `tar.exe`/ZIP APIs, unblocks downloaded EXEs, pins the
  exact `py -3.X` interpreter (including 3.13/3.14+), keeps the window open and
  prints the essential commands at the end.
- **Installs/caching**: verified downloads skip the network when the cached
  archive matches its checksum; unsigned HTTP registry indexes use a TTL cache
  (`nupm.fastcache`); package install progress shows a bar/ETA/jokes too.
- **C++**: rewritten bounded matcher with stack rows and early exit, socket
  timeouts for stale daemon files, more native `fun` actions, C++17 build.

## [1.4.0rc13] — v1.4-rc13 — Pure compatibility, fast startup, clear errors

### Download-page discovery and command reference (latest pass)
- `nupm i --from-page URL` fetches a download/release page, parses its links,
  scores likely downloads for the current OS/arch, shows a numbered list and
  installs the chosen one through the engine (`--list`, `--pick N`).
- Added a standalone `COMMANDS.md` at the repo root listing all 88 commands
  with their purpose, aliases and install-engine options.

### Generic URL installs (latest pass)
- `nupm i --from-url URL --name NAME [--exe PATH] [--archive TYPE] [--version VER]
  [--sha256 HEX]` installs arbitrary tools through the same engine: download,
  verify, safe extraction, executable discovery, shims and manifest. Archive
  type is inferred from the URL; `--archive none` handles a plain executable.

### Standalone install engine (latest pass)
- New `nupm/engine.py`: a stdlib-only install backend that downloads vendor
  release archives directly (no winget/apt/pip/brew), verifies optional SHA-256,
  safely extracts into a private tool store, writes global launchers and tracks
  versions in `tools/installed.json`.
- Built-in recipes for python (Windows embeddable runtime), uv, cmake, ninja,
  node and go. Onboarding now prefers the engine for these tools and falls back
  to the previous guided/manual steps elsewhere.
- `NOVIUM_TOOLS_DIR` overrides the private store; `nupm i <tool> <version>` and
  `nupm setup` both use the engine.

### External tool installs (latest pass)
- `nupm i <tool> <version>` (or `nupm i <tool>@<version>`) installs known external
  tools through the onboarding engine with a pinned version (winget/choco
  `--version`, python ID adjusted for the requested major.minor), plus a
  `--global` scope option. Manual-only targets print the exact command.

### ANSI output fix (latest pass)
- Windows: colour is now emitted only when the console **already** has virtual
  terminal processing enabled (Windows Terminal, VS Code, PowerShell 7) or when
  `FORCE_COLOR` is set explicitly. NUPM no longer switches conhost into VT mode
  and assumes it renders — that produced raw `\\x1b[31m` text in PowerShell 5.1.

### v1.4-rc13 release permissions
- Restored `permissions: contents: write` on the merged release job (the 403
  "Resource not accessible by integration" cause).
- Disabled `generate_release_notes` to avoid the separate release-notes API call
  that also returned 403.

### v1.4-rc12 audit fixes
- `check_release_version.py` reports invalid tags cleanly instead of a traceback.
- WiX bootstrap retries 3× with a curl.exe fallback (same DNS/network issue as
  the embeddable Python fetch).
- CI invokes `install_wix.ps1` with `-ExecutionPolicy Bypass` so PowerShell 5.1
  profile policy can't block it.

### v1.4-rc11 build fix
- Fixed `ModuleNotFoundError: scripts` when `build_windows_installer.py` is run
  as a file (repo root is now added to sys.path).
- CI enables MSVC via `ilammy/msvc-dev-cmd@v1` so the native fast client can be
  compiled and bundled; if no compiler is available the build warns and ships
  with the Python fallback instead of failing.

### v1.4-rc10 CI resilience
- Embeddable Python fetch retries 3× across `NOVIUM_PYTHON_URL`, www.python.org
  and python.org, falling back to curl.exe, then degrades gracefully: the
  release still builds and the installer provisions Python at run time.

### v1.4-rc9 build speed
- Release is now a **single job**: builds Windows EXEs/MSI and Unix packages in
  one workspace and uploads release assets directly. No GB-scale artifact
  upload/download between jobs (the cause of ~2h builds).
- Build outputs (`dist/windows`, `dist/unix`, embeddable Python) are cached by
  source hash; unchanged rebuilds skip PyInstaller/WiX entirely.

### v1.4-rc8 CI fixes
- Explicit `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24=true` in both workflows removes
  the Node 20 deprecation warnings.
- `build-unix` timeout raised from 20 → 90 minutes; artifact uploads use
  maximum compression and 1-day retention to avoid slow transfers.

### Native fast path and persistent daemon (this pass)
- `nupm daemon start|stop|status` runs a loopback server that keeps the CLI
  loaded; `nupm-fast.exe` delegates to it so repeated commands skip Python
  startup entirely (~10–50 ms when the daemon is running).
- Native fast paths expanded to `joke`, `fun fortune|fact|dadjoke|coinflip`.
- No compiler or daemon: the launcher falls through to the normal Python CLI.

### Native fast path and deeper perf (this pass)
- Optional C++ helper (`cpp/fastcli.cpp`, built by `scripts/build_accelerator.py`)
  handles `--version` and typo correction before Python starts; launchers fall
  through to Python with exit code 3 for everything else. CI builds and ships
  `nupm-fast.exe` when a compiler is available; without it, nothing changes.
- Static command index makes in-Python typo correction ~145 ms.

### Performance & installer UX pass
- Pre-parse typo fast path using a static command index: unknown commands now
  resolve in ~145 ms instead of ~800+ ms (no parser/command imports on typo).
- `nupm setup` shows a live progress bar with percentage, step count, ETA and
  rotating jokes during installs, so it never looks stuck.
- Windows zip extraction uses the OS `tar.exe` (faster than Python zipfile for
  the embedded Python runtime), with a zipfile fallback.
- Installers now keep the PowerShell window open and print the essential
  commands (`nupm --version`, `doctor`, `i python …`, `setup --dry-run`, `help all`).

### v1.4-rc7 fixes
- CI no longer assumes `bash` exists on the self-hosted Windows runner: the
  cache-path export, e2e cleanup check and PowerShell syntax check now use
  PowerShell; the POSIX `bash -n` check is skipped on Windows.

### v1.4-rc6 fixes
- Python installs no longer 404 when a patch version isn't published: NUPM
  reads python.org's version index and falls back to the closest published
  version (e.g. 3.12.15 → 3.12.9), with a clear warning.
- Installer PATH entries are now **prepended** (not appended) so NUPM's shims
  win over stale pip launchers; `--force` renames a broken pip `nupm.exe` to
  `.bak`.

### v1.4-rc5 fixes
- `py` launcher matching accepts a matching major.minor when the exact patch
  isn't installed (e.g. requesting 3.12.15 with 3.12.10 available).
- Windows TLS failures now fall back to curl.exe **and** PowerShell
  Invoke-WebRequest; if both fail, an interactive user is asked before an
  unverified retry.
- Build caching: PyInstaller work/spec dirs are kept with `--cache` /
  `NOVIUM_BUILD_CACHE=1`; CI caches the embeddable Python runtime and pip
  downloads with actions/cache@v5.

### Network and py-launcher fixes (latest pass)
- Downloads now retry through the OS-provided `curl.exe` on Windows when TLS
  certificate verification fails (corporate proxy / missing CA store). Added
  `--insecure` and `NOVIUM_INSECURE_DOWNLOAD=1` as an explicit last resort with
  a warning.
- `nupm i python <version>` now checks the Windows `py` launcher first
  (`py -3.14`, `py -3`, …), so Python versions above 3.13 installed via `py`
  are detected instead of re-downloaded.

### Output and force-overwrite fixes (latest pass)
- Windows console: NUPM now enables (and verifies) virtual-terminal processing
  before emitting colour. PowerShell 5.1 without VT support gets plain text
  instead of raw `\\x1b[31m` escapes. `FORCE_COLOR` still overrides explicitly.
- All installers accept a mandatory force/overwrite mode: `-Force` (install.ps1),
  `--force`/`--reinstall` (install.sh) and `--force` (nupm-setup.exe), plus the
  `NOVIUM_FORCE=1` environment override. Previous install directories are
  removed and rebuilt; approval prompts are skipped.

### Bundled Python runtime (latest pass)
- Installers now provision Python themselves: `nupm-setup.exe` embeds an
  optional `payload/python` runtime when built with `NOVIUM_PYTHON_DIR`, and at
  run time uses that, an existing interpreter, or downloads the official
  embeddable runtime (with approval) into the install directory. Launchers and
  shell profiles use absolute interpreter paths — no bare `python`.
- `install.ps1` downloads a private embeddable Python next to the install when
  none exists, and shell profiles always delegate to PATH shims instead of a
  source checkout (which embedded a bare `python` call).

### VM install fixes (latest pass)
- `install.ps1` now fixes the CurrentUser execution policy **early** (so the
  PowerShell profile can load), falls back to installing Python 3.12 with
  winget when no interpreter exists and the self-contained EXEs are unavailable,
  copies launchers into a PATH directory that already exists, verifies `nupm`
  resolves, and pauses before closing when double-clicked (`-NoPause` disables).
- `nupm-setup.exe` logic applies the same execution-policy fix and PATH fallback.

### Installer updates (latest pass)
- Unix package templates (Homebrew, PKGBUILD, RPM, .deb) no longer advertise a
  stale repository: the URL is read from `[project.urls]` in `pyproject.toml`
  (or `NOVIUM_REPO[_URL]` / git remote), never hardcoded in the builder.
- The offline installer embedded in the Unix tarball now locates a real Python
  3.10+ interpreter and embeds its absolute path in the launchers, with exact-line
  PATH persistence.
- Added `[project.urls]` metadata as the single source of truth for the project URL.

### Fresh-PC verification (latest pass)
- Fixed a fresh-PC blocker: the one-line installers defaulted to the wrong
  GitHub repo (`novium/nupm`) instead of the actual release repo
  (`Invarisum/Novium-Universal-Package-Manager`).
- `nupm setup --simulate-fresh` verifies the blank-machine flow without touching
  the host (implies `--dry-run`); `--json` emits the full plan. Tested with an
  empty PATH in a subprocess.
- After each approved install, PATH is re-read so later steps (Python → pip →
  uv) see tools installed earlier in the same run.
- Added `tests/test_fresh_pc.py`: installer repo/guard checks, frozen-exe
  launcher generation, PATH refresh, and an empty-PATH CLI simulation.

### Performance & install updates
- Startup: source checkouts read the version from the adjacent `pyproject.toml`
  instead of importing `importlib.metadata` (and its editable-install finders).
  `import nupm.cli` drops from ~125 ms to ~30 ms; `nupm --version` runs in
  ~120-150 ms on this machine.
- One-line installers now finish the job: after installing the shims and shell
  profile they ask **once** whether to scan/install missing tools, then run
  `nupm setup --yes --no-register`. `-Yes`/`--yes` auto-approves,
  `-NoSetup`/`--no-setup` skips, `-Global`/`--global` keeps the machine-wide path.

### Added
- **`nupm setup`** (aliases `onboard`, `bootstrap`): the explicit first-run
  command for a bare PC. It scans for Python 3.10+, git, curl, pip and optional
  build/language tools, prints a compact plan, and installs/upgrades only what
  the user approves. `--global` switches from per-user to machine-wide (with
  elevation); `--dry-run`, `--only`, `--with-optional`, `--shell`, `--no-register`
  and `--json` are supported. Registration creates launchers, persists PATH,
  installs PowerShell/shell profiles and smoke-tests the result. `doctor` and
  `quickstart` now point at it.
- **Fresh-PC installers:** `install.ps1` falls back to the self-contained
  release EXEs when no Python exists, embeds absolute interpreter paths in its
  shims, registers the PowerShell profile (and repairs a Restricted execution
  policy), and supports `-Global`. `nupm-setup.exe` now writes working `.cmd`
  and `.ps1` shims, always smoke-tests, accepts the legacy self-update switches
  and supports `--global`.
- **Highlighted CLI errors:** a custom argparse parser replaces the old
  "white screen" (a usage dump plus all ~90 subcommands) with a short,
  colour-highlighted message that marks the offending token and prints one
  actionable `Try:` line. Honours `NO_COLOR`, `FORCE_COLOR`, `--json`, `--quiet`
  and non-TTY output.
- **Terminal theme:** a stdlib-only, agentic-CLI-style layer (`nupm/theme.py`)
  with `✻` branding, box panels, status glyphs, dim detail and a braille
  spinner, wired into help, errors, `setup`, `doctor` and `quickstart`. Degrades
  to plain ASCII on legacy consoles; Windows interactive sessions opt into UTF-8.
- **`nupm fun`:** a standard-library-only boredom-relief umbrella with 15
  actions across easter eggs (`fortune`, `fact`, `quote`, `dadjoke`,
  `magic8ball`, `coinflip`, `ascii`), playful jabs (`roast`, `blame`, `excuse`)
  and tiny toys (`timer`, `pomodoro`, `countdown`, `clock`, `list`). ASCII-safe
  on legacy consoles, `--json` friendly, Ctrl-C friendly. The pools now hold
  78 troll lines, 18 typo needles, 20 fortunes/facts/dad jokes and 17 excuses.
- **Compact command correction:** unknown commands now show two lines instead
  of a hint stack, and interactive terminals get a `Run 'nupm <fixed>' instead?`
  prompt that actually dispatches the corrected command on Enter.
- **`nupm benchmark`:** a local, reproducible benchmark panel reporting cold
  CLI startup, parser build, tool-scan and local-registry latency (medians),
  plus install verify/copy throughput extrapolated to a download-free ETA for a
  configurable `--size` (default 150 MB). `--json` emits machine-readable data.
- **Trolls on errors and typos:** a dim, typo-aware joke line now accompanies
  failed commands ("'instl' would be a great command if commands were made of
  typos"). Enabled in interactive sessions by default; `NOVIUM_TROLL=0` opts out,
  `NOVIUM_TROLL=1` forces it on. Always suppressed for `--json`, `--quiet`,
  agents and non-TTY output.

### Changed
- **Startup:** command modules are imported on first use instead of all at
  once; tool detection is cached on disk (6h TTL) so `b`/`r`/`quickstart` no
  longer spawn 9–14 version probes per invocation, and unchanged software
  ledgers are no longer rewritten. Warm `import nupm.cli` dropped ~3x.

---

## [1.3.0] — General-purpose, extensible, portable

Plugins, scaffolding, workspace local linking, a composite GitHub Action and
portable Linux/macOS artifacts. Coverage remains at 99% with 1,933 tests.

---

## [1.2.0] — Calm, observable, shareable

A productivity and trust release. NUPM now knows what software is installed,
coordinates with the external toolchain, explains what it is doing, and shares
files/packages across machines.

### Added
- Software accounting: global + per-project ledgers, tool detection, missing-tool
  and upgrade recommendations, tool delegation and `.novium/toolchain/bin` shims.
- Security hardening: policy, locked TOFU trust, host-scoped credentials,
  redaction, strict path/symlink guards and a hash-chained audit log.
- Calm UX: global quiet/json/yes/non-interactive/verbose/explain flags, agent
  preset, progressive help, `quickstart`, `explain`, `doctor --fix`, prompt
  themes, update digest, cache disk usage and install estimates.
- Observability: elapsed summaries and real download ETA.
- Multi-file fetch manifests with per-file checksums, ETA and batch summaries;
  `fetch --background` queues via the job system.
- LAN file sharing (`nupm share serve|list|pull|push`) and project-scoped
  `nupm cache share` bundles.

### Changed
- Coverage raised to 99% overall (1,869 tests), with 50 of 58 modules at 100%;
  coverage floor now 97%. Version metadata synchronized at 1.2.0.

---

## [1.1.0] — Runner/builder split, shell control & offline registry

### Changed
- `novium` is now a focused **runner/builder** (build/run/test/lint only), targeting
  the current project or a workspace member. The full family umbrella CLI
  (`list`, `i`, `runtime`, `use`, `doctor`, ...) is preserved as `nupm novium ...`.
- `nupm` task dispatch is now **zero-config**: when `novium.json` declares no
  `ecosystem.nupm.<task>` command, build/run/test/lint are inferred from
  `package.json` scripts, Makefile targets and conventional Cargo/Go/CMake/Python
  commands. Declared tasks still take priority.

### Unreleased (v1.3 work)
- Plugin system: entry-point + local plugin discovery, enable/disable settings,
  `nupm plugin list|enable|disable|info`, command and hook registration.
- Project scaffolding: `nupm new <lang|python|cabi|rust|workspace> <name>`
  and `nupm new list`.
- Workspace local linking: members resolve to each other during dependency
  resolution; `nupm workspace link` shows local links.
- Startup fast path for `--version` and lazy module/command imports.
- Composite GitHub Action `setup-nupm` and portable Linux/macOS artifacts
  (deterministic tarball, Homebrew formula, PKGBUILD, RPM spec, optional .deb).
- Unified backend facade: `nupm install/remove/list/search --via pip|uv|cargo|go|apt`
  delegates to the right package manager (no shell=True), records usage in the
  software ledger, and supports `--dry-run`/`--json`. apt never runs without
  explicit `--yes`.
- Task trust: `task_policy=ask|always|never` (`NOVIUM_TASK_POLICY`), per-project
  `.novium/task-trust.json` allow/deny list with hashed commands, and
  `nupm task trust|list|allow|deny|clear`.
- Verified self-update: registry artifacts are downloaded, SHA-256 verified and
  Ed25519 signature checked before installing (EXE/MSI/wheel/source tarball);
  local-checkout reinstall requires an explicit flag.
- MSI installer built with WiX (`scripts/install_wix.ps1`,
  `scripts/build_windows_msi.py`) and attached to releases.
- Windows release artifacts: `nupm-setup.exe` (self-installing, PATH-aware,
  idempotent) plus standalone `nupm.exe` / `novium.exe`, built by PyInstaller in
  CI and attached to every release. README install links now point at the real
  repository.
- LAN file sharing: `nupm share serve|list|pull|push` (stdlib HTTP peer, loopback
  by default, optional shared token, traversal-safe names, size-capped atomic
  uploads/downloads) and `nupm cache share` project-scoped offline bundles.
- Prompt themes (`nupm shell prompt --theme plain|compact|color|minimal`,
  `NOVIUM_PROMPT_THEME`, `NO_COLOR`), deep `nupm explain <command>` with audit
  timeline, and `nupm fetch --background` queued through the job system.
- Multi-file fetch manifests: `nupm fetch --from urls.txt` (url, optional dest
  and per-file sha256), per-File ETA progress and an aggregate size/time summary.
- `nupm i --estimate` previews the resolution plan, archive sizes (probed from
  registry metadata, `file://` or HTTP HEAD) and a rough download time.
- `nupm cache du [--json] [--top N]` reports cache disk usage, largest packages
  and reclaimable bytes.
- `nupm doctor --fix` applies safe one-shot project fixes; `nupm shell prompt`
  prints a compact one-line status for shell prompts; `nupm outdated --digest`
  groups upgrades with exact commands.
- Timing feedback: one-line install/build elapsed summaries and throttled
  download progress with a real ETA (from byte progress + `Content-Length`),
  suppressed for tiny files and in `--quiet`/`--json` mode.
- Calm UX: global `--quiet`, `--json`, `--yes`, `--non-interactive`, `--verbose`
  and `--explain` flags (plus the `NOVIUM_AGENT=1` preset), progressive help
  (`nupm help all`), `nupm quickstart`, `nupm explain`, self-update `--check`,
  actionable `Try:` hints and gentler gate wording. Self-update notices are
  quiet by default. See `docs/UX.md` and `docs/JSON_SCHEMA.md`.
- Security hardening: a centralized policy (`nupm.guard`), fail-closed signature
  and checksum checks, a locked TOFU trust store, host-scoped credentials,
  credential redaction, strict path/symlink guards, permission tightening and a
  tamper-evident audit log. See `docs/SECURITY.md`.
- Global (`~/.novium/installed.json`) and per-project (`.novium/installed.json`)
  ledgers track detected tools, versions, usage and NUPM-managed packages;
  refreshed on install and on build/run/test planning.
- `nupm software <list|scan|recommend>` and
  `nupm toolchain <detect|list|exec|shims|recommend>` (also available through
  `novium` and `nupm novium`) provide inventory, missing-tool and upgrade
  recommendations, delegated tool execution with the isolated environment, and
  `.novium/toolchain/bin` shims so cmake/gcc/ninja/cargo/pip/uv/go/apt work
  alongside NUPM continuously. See `docs/SOFTWARE.md`.
- `nupm shell init <powershell|pwsh|bash|zsh>` generates (or `--install`s)
  profile snippets that shadow the shims with functions and set/control the
  `NOVIUM_*` `$env:` variables, with `Novium-Env-*` / `Novium-Which` helpers.
- A small **bundled offline registry** (`registry/registry.json` plus sample
  packages) so `search`/`info`/`install` work out of the box without a network.
- Registry indexes may now be given as a directory (auto-loads `registry.json`),
  a bare Windows path, or an HTTP(S) URL; relative package URLs resolve against
  the index location and nested `options` are flattened for handlers.
- Subcommand-level `--registry` no longer shadows the global flag.

### Fixed
- Both bootstrap installers now persist PATH, install `nupm`/`novium`/
  `novium-upm` shims, check every Python candidate for 3.10+, reject unsafe tar
  paths, and are idempotent. Windows PowerShell 5.1 quoting and native-stderr
  handling were corrected. Installers now smoke-test the generated launchers,
  use staging directories so a failed clone leaves an existing install intact,
  match PATH entries exactly, and are syntax-checked in CI.
- Version metadata is synchronized at 1.1.0 across `pyproject.toml`, `pixi.toml`
  and the runtime fallback.
- Install-engine bugs: URL installs without metadata no longer all resolve to
  `package`; the resolution cache key no longer changes as the local cache grows
  and now uses a Windows-safe filename (a `:` produced an NTFS alternate data
  stream, so the cached plan was never found); PowerShell is detected correctly
  from `COMSPEC`; kind-qualified specs now match registered sources; dead code
  after an early return was removed.
- Platform/security correctness: ARM64 Linux now emits canonical `aarch64` wheel
  tags; Windows host tags no longer claim every architecture; Ed25519 signatures
  over empty files verify; unknown interpreters report consistent `py*` tags.
- Runtime manager: plain-file URL installs create their parent directory, and
  removing the active runtime no longer raises `KeyError` from a stale on-disk
  list (it now picks the newest remaining version).
- Hardening detects stale fingerprints in legacy lockfile names; PyPI translation
  no longer pairs a requested version with another release's artifact URLs.
- Command handlers: tar imports reject absolute members, `list`/`verify` use
  plain package names instead of kind-qualified lockfile keys, `config set` uses
  a reachable legacy fallback, and `--pin` now resolves exact versions.
- Test coverage raised from 78% to **94%** overall; 16 modules and the whole
  install engine reach 100% statements. The coverage floor is now 92%.

### Fixed — security
- TOFU pinning bypass (a new publisher/key could be auto-pinned even with
  `--publisher-key`), registry token exfiltration to other hosts/redirects,
  arbitrary file writes via package names in fetch paths and dangling symlinks
  in the cache/content store, invalid checksums in URL installs and frozen
  installs, unverified cached plans/content, command injection through generated
  activation/profile scripts, tar extraction traversal in the Windows installer
  on Python 3.10/3.11, misleading self-update integrity claims, and partial
  files published by parallel downloads.

### Fixed — CI
- The cleanup check now runs under bash on every OS (it failed on Windows),
  dependencies come from one `.[dev,signing]` install, installer syntax is
  validated, installed launchers are smoke-tested, the bundled registry is
  verified, pre-commit config is validated, and jobs have timeouts plus
  concurrency cancellation. Release creates one release with both installers
  and rejects tags that disagree with `pyproject.toml`.

---

## [1.0.0] — Workspace-Centric Workflows

Turns NUPM into the one-stop front-end for the whole Novium stack: a single CI
gate, workspace-aware task dispatch everywhere, and portable/shared caches.

### Added — CI gate
- `nupm ci` (alias `nupm check`): one-shot `sync → build → test → harden → lock
  → audit → sbom` pipeline with per-stage `PASS`/`FAIL`/`SKIP` reporting.
  Every stage is individually skippable (`--no-build`/`--no-test`/`--no-harden`/
  `--no-audit`/`--no-sbom`/`--no-workspace`); `--json` emits
  `{"ok": …, "stages": [...]}` and sub-stage chatter is suppressed so the output
  is pure JSON.

### Added — Workspace-aware task dispatch
- `b`/`build`, `r`/`run`, `t`/`test`, `stress`, `clean` and the new `lint`
  command all accept `--software NAME` (member key, folder name, or path).
- `nupm/smart.py`: `declared_task()` + `TASK_ALIASES` read a member's
  `ecosystem.nupm.<task>` command; `t`/`test` prefer a declared `test` (or
  `stress`) task before falling back to the stress framework.
- New `nupm lint` runs the declared `ecosystem.nupm.lint` task (no-op with a
  hint when absent).

### Added — Workspace graph & targeted builds
- `nupm workspace graph [--format dot|mermaid|json]` renders the member
  dependency graph (`member_graph()`).
- `nupm workspace build [member] [--members A,B]` builds a subset plus its
  prerequisite closure in topological order (`topo_order()`/`build_selected()`);
  it now returns non-zero if any member fails.

### Added — Policy, SBOM & cache
- Versioned license policy: `nupm licenses` merges a committed
  `.novium/policy.json` (or a `policy.licenses` object in `novium.json`) with the
  CLI flags (CLI wins).
- `nupm sbom --diff A B [--json]`: compare two SBOM sources and report
  added/removed/changed components (exits non-zero on drift).
- `nupm outdated --workspace [--json]`: survey every workspace member.
- `nupm cache export --out FILE` / `nupm cache import FILE`: portable gzip tar of
  the package + object stores (import is confined to those stores; escaping
  members are rejected).

### Added — Environment, completion & launcher
- `nupm env run -- <command>`: execute a command with the isolated environment
  applied (derived on the fly when `.novium/env` is absent).
- `nupm completion bash|zsh|powershell`: print a shell completion script
  (`nupm/completion.py`); `nupm/cli.py` refactored into `build_parser()` + a thin
  `main()` so the parser is reusable.
- Self-invokable `nupm` shim: `ensure_nupm_launcher()` writes a `nupm` shim
  (`.cmd`/`.bat` on Windows) into the cache's `bin/` and `_run_shell` prepends it
  to `PATH`, so a member's declared command may call `nupm` even from a source
  checkout.

### Fixed
- `nupm env <action>` no longer mis-parses trailing options: the greedy
  `argparse.REMAINDER` is re-split so `--path`/`--venv`/`--dry-run` before `--`
  belong to `env`, while tokens after `--` are the `env run` command.

### Added — Generic downloader (`nupm fetch`)
- New `nupm fetch <url>... ` (alias `nupm download`) fetches files from
  `file://`, `http://` and `https://` sources — the low-level primitive behind
  every ecosystem handler. Supports `-o/--out` (file or directory),
  `--checksum`/`--sha256`/`--algo`, `--jobs N` parallel downloads, `--timeout`,
  `--max-bytes`, `--no-resume`, `--stdout` and `--json`.
- `nupm/downloader.py`: stdlib-only streaming downloader with incremental
  hashing, size caps, bounded retries with exponential backoff, and `Range`
  resume via a `<dest>.part` sidecar published with an atomic `os.replace`.
  Checksum/size verification runs **before** the rename, so a bad digest never
  publishes the destination (raises `ChecksumMismatch`, a `SecurityError`).
- Resume is **validator-guarded**: the response `ETag`/`Last-Modified` is stored
  in a `<dest>.part.meta` sidecar and replayed as `If-Range`, so a changed
  remote object can never be spliced onto a stale partial (a partial with no
  validator, or a mismatching URL, is discarded and re-fetched). Non-retryable
  HTTP statuses (4xx other than 408/409/425/429) fail fast without retrying,
  `5xx`/network errors retry with backoff, and a `416` mid-resume restarts the
  file from scratch.
- `nupm.downloader.read_bytes()` fetches a small document fully into memory
  (bounded, retried); the registry client (`_http_get_bytes` /
  `download_package`) now delegates to it so index reads, archive fetches and
  `nupm fetch` share one hardened transport implementation.
- `--stdout` now honours `--checksum`/`--sha256`: the payload is spooled to a
  temporary file (never held in memory, bounded by `--max-bytes`) and verified
  **before** a byte is emitted (a mismatch exits non-zero having written
  nothing), instead of silently ignoring the checksum.
- A disk write failure during a download (`ENOSPC`, …) is raised as a fatal
  `DownloadError` instead of being retried as a transient network error.

### Added — Upstream ecosystem index clients
- `nupm/indexes.py`: `PyPIIndex` (PyPI JSON API) and `CratesIndex` (crates.io
  API) translate an upstream package's published metadata into NUPM's
  registry-entry shape (kind, source, sha256, dependencies, and — for wheels —
  a platform-tagged `artifacts` list), so the existing resolver/artifact
  selection can consume Python and Rust packages.
- `nupm index pypi|crates NAME [--version V] [--no-deps] [--json]` queries an
  ecosystem index and prints the translated entry. Mirrors are supported via
  `NOVIUM_PYPI_URL` / `NOVIUM_CRATES_URL`; PEP 440 / cargo requirements are
  best-effort mapped to NUPM constraint syntax (`~=`→`~`, `===`→`==`).
- Cargo version requirements are translated with cargo semantics: a bare
  version is a **caret** range (`0.8` → `^0.8`) and `1.2.*` → `~1.2` (exact /
  operator requirements pass through), so crate dependency ranges are neither
  over-tightened nor silently widened.
- Multi-interpreter wheels (`py2.py3-none-any`) are tagged with the running
  interpreter family (`py3`) rather than the first filename tag, so a universal
  wheel is never mis-flagged as incompatible during artifact selection.
- PEP 508 environment markers are evaluated against the running host, so
  requirements gated on another platform/interpreter (and `extra == ...`
  optional dependencies) are dropped rather than over-included.
- `nupm index pypi|crates NAME --all` lists every published version (PyPI from
  the release map, crates.io from the versions list); crate "latest" is the
  **SemVer maximum**, not the API's ordering.

### Added — C/C++ backend
- `nupm/cpp.py` discovers a package's headers/style (`discover_layout()`),
  normalises link names (`normalize_library_name()`), and emits `pkg-config`
  files (`render_pkgconfig()`/`write_pkgconfig()`).
- The `cabi` handler now delegates to this backend and records
  `pkgconfig_dirs` in `.novium-cdeps.json` (`schema_version` bumped to `1.1`).

### Changed — Cross-platform hardening
- `nupm/platform_tag.py` detects the Linux libc (glibc/musl, overridable via
  `NOVIUM_LIBC`), the running macOS version, and PyPy interpreter tags, and
  expands the generated manylinux/musllinux/macosx wheel-tag matrices.
  `host_platform()` now carries the libc suffix on Linux (`linux-x86_64-musl`).
- Handler install paths accept Windows drive-letter sources and unify library
  discovery across `.so`/`.dylib`/`.dll`/`.a`/`.lib`.

### Added — Tests & docs
- `tests/test_workflows.py`: `ci`/`check`, per-member task dispatch, versioned
  license policy, workspace graph/targeted build, `sbom --diff`,
  `cache export/import`, `env run`, and shell completion.
- New suites for the previously uncovered layers: `tests/test_actions.py`
  (build/run actions, argument rejection, isolated env, Python fallback),
  `tests/test_builders.py` (toolchain detection/dispatch), and
  `tests/test_selfupdate.py` (hardened release trust gate); `test_handlers.py`
  now covers the cache-hit and on-disk-source install branches for every
  handler, and `test_properties.py` property-tests workspace topological order.
  New suites cover the downloader (`tests/test_downloader.py`, including an
  in-process `Range` HTTP server), the C/C++ backend (`tests/test_cpp.py`) and
  the upstream ecosystem clients (`tests/test_indexes.py`), plus the expanded
  platform tags.
  Full suite is **403 tests, all passing**, with total coverage raised to
  **78%** (`fail_under = 74`).
- README §4.1/§4.6/§4.7/§8/§10 and `docs/COMMANDS.md` document the new commands;
  version set to 1.0.0 across `pyproject.toml`, `nupm/__init__.py` and
  `novium.json`.

### Added — Repository & CI hygiene
- `.github/workflows/ci.yml` gains a `ci-gate` job that runs
  `nupm ci --no-build --no-test --no-workspace --json` and, on pull requests,
  reports SBOM drift against the base revision (informational).
- `novium.json` `ecosystem.nupm` now declares `lint` and `ci` tasks.
- `scripts/sync-docs.ps1` re-mirrors the documentation set into the separate
  `docs-ghost/` repository (optional `-Commit`).
- `.gitattributes` (LF normalisation + binary markers) and `.editorconfig`
  (UTF-8/LF/A-4, 2-space JSON/YAML) for consistent cross-platform checkouts.

## [0.2.0] — Four Pillars & Environment Isolation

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
- `pixi.toml`: version realigned to 0.2.0 and kept in lockstep with
  `pyproject.toml` by a test.
- `docs/ARCHITECTURE.md`: pillar→module→invariant contract.
- `tests/test_pillars.py`: conformance guard enforcing the pillar invariants
  (handler/store-map agreement, env exposes real stores, lockfile
  reproducibility, solver topological order, constraint completeness).
- `tests/test_iac.py`: machine-validates the IaC (TOML/YAML structure, version
  lockstep, `Dockerfile` `FROM`, and `nupm h` IaC findings).

### Hardened — P0 correctness & supply-chain review fixes
- `nupm/manifest.py`: `SemVer` is now **strict** (validates numeric components
  and prerelease identifiers) and **hashable**, with full SemVer-2.0.0
  numeric-prerelease precedence. `SemVer.try_parse()` returns `None` for
  untrusted catalog strings and is used by the solver and `nupm outdated`.
  `VersionConstraint` now validates in `__post_init__` and **fails loudly** on
  malformed atoms and space-separated AND (`>=1.0.0 <2.0.0`).
- `nupm/registry.py`: downloads are **size-bounded** (`INDEX_MAX_BYTES`,
  `NOVIUM_MAX_DOWNLOAD_BYTES`, default 8 GiB) and **retried with backoff**
  (`HTTP_TIMEOUT`, `HTTP_RETRIES`); registry-unavailable errors are surfaced
  instead of being silently swallowed into an empty index.
- `nupm/locking.py`: cross-platform advisory `FileLock` (msvcrt/flock);
  `PackageCache.store_archive/store_directory` and `publish_local` now write
  under the lock, and `registry.json` is written **atomically** (temp + replace).
  The embedded `RegistryHTTPServer` is threaded and disables directory listing.

### Added — Supply-chain signing (Ed25519, optional)
- `nupm/signing.py`: key generation, detached Ed25519 signatures, a canonical
  JSON serialization, and a **TOFU `TrustStore`** that pins a publisher's key on
  first use and refuses a later key change.
- Registry indexes and package archives may be signed; `--require-signature`
  **fails closed** via the new `RegistrySignatureError` (never degraded by the
  registry-unavailable fallback), and `--publisher-key` pins a publisher
  out-of-band.
- New commands: `nupm keygen`, `nupm sign-index`, `nupm trust list|add|remove`;
  `nupm publish --key --publisher` signs published archives.
- `pyproject.toml`: optional extra `nupm[signing]` (`cryptography>=41`); without
  it the installer degrades cleanly to checksum-only mode.

### Added — CI, lint & type gates
- `.github/workflows/ci.yml`: lint + type-check, a test matrix (Linux +
  Windows × Python 3.10–3.13) with coverage, the hardening gate, lockfile
  integrity, and `docker compose config`.
- `pyproject.toml`: `[tool.ruff]` (E/F/W/I/B/UP/C4/SIM/RUF), `[tool.mypy]`,
  `[tool.coverage]`, and a `dev` extra (`ruff`, `mypy`, `coverage`,
  `hypothesis`). `pixi.toml` gains matching deps and `lint`/`type`/`coverage`/
  `ci` tasks. The whole tree is ruff-clean and mypy-clean.

### Added — Search, plan preview & isolated runs
- `nupm search [query] [--kind K] [--json]`: query registry indexes for
  matching packages with their versions/description.
- `--dry-run` on `install`/`sync`/`update`/`add`/`remove` (+ `--json`):
  resolve and print the plan (host-selected artifact per package) **without**
  writing a lockfile, mutating the manifest, downloading, or installing.
- `nupm r`/`run` now executes inside the project's isolated environment
  (`.novium/env`) when present; disable with `--no-env`.

### Changed — Module layout & single version source
- Split the ~1500-line `nupm/cli.py` god-file into `nupm/cli.py` (argparse
  front-end + re-exports), `nupm/commands.py` (one handler per subcommand) and
  `nupm/install.py` (the resolve→artifact→fetch→install→lock engine).
- `nupm.__version__` now comes from the installed distribution metadata
  (`importlib.metadata`) with a source-checkout fallback; `selfupdate` no
  longer reparses `pyproject.toml`. `requires-python` aligned to `>=3.10`.

### Added — SBOM, licenses & content-addressed storage
- `nupm/sbom.py` + `nupm sbom [--out FILE] [--format cyclonedx|spdx] [--workspace] [--timestamp]`:
  emits a CycloneDX **1.5** document (components with SHA-256 hashes,
  `pkg:novium/...` purls, kind/source properties, declared licenses; plus a
  dependency graph), an **SPDX 2.3** document with `--format spdx`, or — with
  `--workspace` — a single aggregated document for every workspace member.
  Output is **byte-reproducible** — the serial/nonce is a deterministic hash of
  the pins, not a random UUID — so SBOMs are committable and diffable.
- `nupm licenses [--json] [--strict] [--allow A,B] [--deny X,Y]`: license
  inventory for the project and every locked dependency; undeclared licenses
  report as `UNKNOWN`, `--strict` exits non-zero (CI-friendly), and
  `sbom.evaluate_license_policy()` enforces an allow-list/deny-list policy gate
  (SPDX-token aware; `UNKNOWN` fails an allow-list but not a deny-list).
- `nupm/cas.py`: a **content-addressed object store** — extracted trees are
  stored once under their content hash and **hardlinked** into each project
  store (byte-copy fallback across volumes). `store_archive`/`store_directory`
  now record `contentHash`; `nupm cache verify` re-hashes the tree *and* every
  object, `nupm cache objects` shows dedup stats, and the new `nupm cache gc
  [--dry-run]` mark-and-sweep prunes unreferenced objects plus incomplete temp
  fetches (`ContentStore.prune()` / `PackageCache.gc()`).

### Added — Workspace software targeting (`nupm b|r --software`)
- `nupm b` / `nupm build` and `nupm r` / `nupm run` accept `--software <member>`
  to build or run **any** top-folder workspace member from one place. The member
  is resolved by key (`test-framework`), folder name (`Novium Test framework`)
  or path (case/space/underscore-insensitive); its own declared
  `ecosystem.nupm.build`/`run` command is then used, and extra args pass through
  after `--` (e.g. `nupm run --software test-framework -- -d target`).
- Member-declared build/run commands that call `nupm` (e.g.
  `nupm workspace build`) now work even when NUPM is only run from a source
  checkout: `nupm/smart.py` materialises a small `nupm` shim (pointing back at
  the current interpreter + entrypoint) onto `PATH` before running the command.

### Added — Hermetic installs & offline vulnerability audit
- `nupm install --frozen`: installs **verbatim from the lockfile** with no
  re-resolution (the lockfile is the source of truth for versions/sources/
  checksums), rebuilding the plan in dependency order and refusing to run when
  the manifest has drifted (fingerprint/contentHash mismatch or a declared
  dependency missing from the lock).
- `--offline` on the whole install family: never touches the network — the
  registry index and all fetches are skipped, only the local cache is used, and
  an install fails loudly on a cache miss. `--frozen --offline` yields a fully
  hermetic, reproducible install. Both honour `NOVIUM_FROZEN` / `NOVIUM_OFFLINE`.
- `nupm/audit.py` + `nupm audit [--advisories FILE] [--no-vuln] [--json]`:
  an OSV-inspired advisory scan over every locked package. Ships a small bundled
  advisory set so it works **with no network**; extra/override records load from
  `--advisories FILE` or `NOVIUM_ADVISORIES`. Findings (id, severity, affected
  range, fixed version) make `audit` exit non-zero.

### Added — Repo hygiene, property & e2e tests
- `LICENSE` (MIT), `SECURITY.md` (threat model + disclosure), `CONTRIBUTING.md`.
- `tests/test_properties.py`: hypothesis-based laws for SemVer parsing/ordering,
  operator⇔`cmp` agreement, and the invariant that **any** plan the solver
  returns is constraint-satisfying and topologically ordered.
- `tests/test_http_signing.py`: publish → sign index → authenticate → download
  end-to-end over the embedded `RegistryHTTPServer`, including fail-closed
  unsigned/tampered/corrupt cases.
- `.pre-commit-config.yaml`: local (`language: system`) hooks that run the CI
  gates — ruff + mypy + lockfile integrity on commit, hardening gate + unit
  suite on push. `pre-commit` added to the `dev` extra; CI runs
  `pre-commit run --all-files`.

### Added — Packaging & quality gates
- `nupm/py.typed` (PEP 561 marker) shipped in the wheel; a `package` CI job
  builds the wheel, installs it, asserts the marker ships, and runs
  `nupm --version`.
- Top-level `--version` flag; coverage floor (`fail_under = 65`) in
  `pyproject.toml` so the suite cannot silently regress.

### Added — Trust rotation & transactional `nupm add`
- `TrustStore.rotate_publisher()` + `nupm trust rotate <publisher> <new-key>`:
  explicit key rotation for a **pinned** publisher (refuses to establish a pin
  for an unknown publisher, so rotation can never silently bootstrap trust).
- `nupm add` is now **transactional**: the dependency is applied to an in-memory
  manifest, then resolved and installed, and `novium.json`/the lockfile are
  written only on success. A failed add leaves the manifest byte-for-byte
  unchanged (previously the manifest was mutated before resolution).

### Added — Tests
- `tests/test_solver.py`, `tests/test_lockfile.py`, `tests/test_env.py`,
  `tests/test_platform.py`, `tests/test_pillars.py`, `tests/test_iac.py`,
  `tests/test_semver.py`, `tests/test_registry.py`, `tests/test_signing.py`,
  `tests/test_features.py`, `tests/test_properties.py`,
  `tests/test_http_signing.py`, `tests/test_sbom.py`, `tests/test_cas.py`,
  `tests/test_audit.py`; full suite now **213 tests, all passing**.

### Changed — Documentation
- README rebranded to v0.2 with a "Four Pillars" section (§4.3),
  Infrastructure-as-Code (§4.4), Supply-Chain Signing (§4.5), Search/plan
  preview/isolated runs (§4.6), SBOM/licenses/content-addressed storage (§4.7)
  and Hermetic installs & vulnerability audit (§4.8).

## [0.1.0] — Initial unified release

First unified release covering the entire Novium software stack.

### Added — Tiny commands
- One-letter commands usable from **every** member folder through the bundled
  `nupm.py` shim: `nupm i` (install), `nupm b` (build), `nupm r` (run),
  `nupm t` (test), `nupm up` (update), `nupm h` (harden) — plus full-name
  aliases `build`, `run`, `test`, `install`-family, `self-update`/`up-self`.
- `nupm r -- <args>` forwards arguments to the application.
- Manifest-driven execution: `ecosystem.nupm.build` / `ecosystem.nupm.run`
  (fallback: CMake / Cargo / Go / Python / `.nom` auto-detection).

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
- README branded as **Novium Universal Package Manager v0.1**: headline
  features, full 36-command reference (§4.1), v0.1 mechanism docs (§4.2),
  11-point hardened security architecture (§9), 61-test suite matrix (§10).
- Workspace contract (`novium.workspace.json`) now lists the tiny commands
  and the harden gate under `contracts.nupm`.

### Tests
- `tests/test_smart.py` (13 tests) and `tests/test_hardening.py` (18 tests);
  full suite: **61 tests, all passing**, alongside the original 29.
