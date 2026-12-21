# NUPM Roadmap

## Scope

**Turn a fresh Windows, Linux or macOS PC into a ready-to-code, local-AI
development machine — and reuse one cache across projects.**

Everything below serves that one promise: if it doesn't make a fresh machine
code-ready faster, or make the shared cache more reusable, it's out of scope.
NUPM is a **terminal command suite** (`setup`, `i`, `b`, `r`, `t`, `doctor`, …)
with a shared cache, trust model, and speed contract — it orchestrates real
tools (cargo, cmake, pip, git…); it does not reimplement them.

Status tags: **Now** (in progress) · **Next** · **Later** · **Exploring**.

---

## v1.4-l2 — stable *(shipped 2026-12-18)*

The consolidation release: one command surface, one error language, one
registry, one undo story.

- [x] **Error codes everywhere** — every failure prints an `X-XX` code with
  an inspection, an always-works fix route, and a link to
  [docs/error_codes.md](error_codes.md) (74 codes); `nupm code` explains them
  in the terminal.
- [x] **Per-file history** — `nupm log` / `nupm restore` for everything NUPM
  writes; restores are snapshotted, so undo always works.
- [x] **Zero-config hosted registry** — `nupm search`/`nupm install` work
  out of the box; 1,000+ winget packages in NUPM's own download pipeline;
  bare-name resolution (`nupm i blender`); category filters
  (`--browser`, `--lang`, `--editor`, `--media`, `--dev`, `--runtime`,
  `--terminal`).
- [x] **Machine-readable everywhere** — `--json` on search/install/list/tree/
  why/verify/status/doctor/uninstall; error envelopes carry the code.
- [x] **Universal `--dry-run`** on every command, plus preview-by-default
  mode (`nupm config set dry_run true`).
- [x] **winget end to end** — `--via/--thru winget`, Chocolatey `.nupkg`,
  brew formula with real URL+SHA, Debian `.deb`, RPM spec, Arch `PKGBUILD`.
- [x] **Installer without restarts** — launchers land on an already-on-PATH
  directory; restart asked for only when genuinely needed.
- [x] **Quality floor** — 2,800+ tests, 100% statement + branch coverage on
  the combined three-platform CI gate, ruthless-tier stress run green.

---

## v1.5 — Command suite *(Now)*

The freeze/consolidation release. No new subsystems; make the existing ~70
commands behave like one suite.

- [ ] **Tier the command surface** — Tier 0 daily loop (`setup`, `i/add`, `b`,
  `r`, `t`, `lint`, `up`, `h`, `doctor`; `novium` = Tier 0), then project,
  deps/cache, system/toolchain, trust, extras. `nupm help` shows Tier 0;
  `help all` shows everything.
- [ ] **Normalize family verbs** — one lifecycle vocabulary (`list`, `show`,
  `use`, `remove`, `clean`) across `runtime`/`toolchain`/`cache`/`workspace`;
  old spellings become aliases.
- [ ] **Alias policy** — Tier 0 aliases (`i/b/r/t/h/up`) permanent; synonym
  pile (`onboard`, `bootstrap`, `up-self`, `download`, `dev`/`llama`, `check`)
  deprecated with warnings in 1.5, removed in 2.0.
- [ ] **Output contract enforced** — human output by default, `--json` /
  `NOVIUM_AGENT=1` everywhere, one `Try: <command>` line on failure,
  documented exit codes; contract tests run Tier 0/1 commands in JSON mode.
- [ ] **Speed contract** — every command declares daemon-safe (fast path via
  `nupm-fast`) or heavy; `nupm benchmark` budgets enforced in CI.
- [ ] **Shell init = suite entry point** — shims, completion, env helpers,
  prompt indicator; raw tools keep working underneath via toolchain shims.
- [ ] **Plugin API stabilized** — the suite extends without core bloat.
- [ ] `COMMANDS.md` reorganized by tier.

## v1.6 — Installer & distribution *(Next)*

- [ ] **Better installer experience** — component picker, honest progress,
  resumable downloads, clear before/after summary, quiet/JSON modes for
  automation kept throughout.
- [ ] **Optional toolchain components** — git, gpg, cargo, cmake, msys2,
  ninja, clang, golang become opt-in choices in the installer (winget IDs or
  engine recipes), instead of all-or-nothing provisioning.
- [ ] **Winget: get NUPM into the index** — publish `Invarisum.NUPM` manifests
  to `winget-pkgs`; `doctor`/`self-update` recognize winget installs.
  (Winget is already used internally by `setup`/installers for dependencies.)
- [ ] **macOS support completed** — currently "in progress"; parity with
  Windows/Linux install + shell paths.
- [ ] **Code signing** — signing certificate or Azure Trusted Signing
  provisioned; SmartScreen disappears (the release workflow already wires
  both paths — account-side step only).

## v1.7 — Crypto & trust *(Later)*

- [ ] **AES support** — AES-GCM encryption for bundles, LAN shares, and
  optionally the cache at rest, with key management in the trust store.
  (SHA-256 verification is already the baseline for every download.)
- [ ] **Native GPG support** — verify GPG-signed upstream sources; optional
  GPG signing alongside the existing Ed25519 flow; key import + TOFU trust.

## v1.8 — Networking, API & device sync *(Later)*

- [ ] **Better networking** — mirror/registry failover, bandwidth limits,
  resumable parallel fetch tuning, LAN registry discovery.
- [ ] **Novium API** — a service API over registry/cache/sync for other
  Novium tools and third parties.
- [ ] **NFTP + device sync** — Novium File Transfer Protocol (succeeding the
  stdlib-HTTP `share`), device pairing, cache/manifest/bundle sync with an
  explicit conflict policy.

## v1.9 — Public package suite *(Later)*

- [ ] **200+ public packages** — curated, signed, searchable packages in the
  public registry, with a community contribution + review path.
  Sequenced after networking/trust/API so packages are worth trusting.

## v2.0 — Microsoft Store *(Later)*

- [ ] **Microsoft Store release** — MSIX packaging + Store submission.
  Store signing is a bonus: it removes the SmartScreen problem entirely.
  Sequenced after installer maturity (winget/MSIX share the manifests).

## Exploring (no version committed)

- Interactive TUI picker over the suite (`nupm` with no args in a TTY)
- Per-project wrapper activation (enter dir → wrapped env, leave → raw shell)
- Documentation site generated from `COMMANDS.md`
- `nupm mirror` — self-hosted registry mirror with pull-through caching

## Feedback round *(TBD)*

Reserved for post-release feedback items — to be added after v1.4/v1.5
public feedback comes in (GitHub issues, X). Triage rule when adding:
user-visible pain first, then suite consistency, then new surface.
