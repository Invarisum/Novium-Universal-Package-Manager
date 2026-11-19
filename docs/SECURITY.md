# Security model & hardening (v1.2)

NUPM's security posture is **fail-closed where it matters**: signatures, checksums
and trust pins are enforced before content is cached or installed, and nothing
is printed or logged with credentials intact.

## Security policy

`nupm.guard.load_policy()` centralizes the switches (CLI help: `nupm security`
is not required — these are environment/config controls):

| Control | Environment | Config key | Default |
|---|---|---|---|
| Require checksums on cached content | `NOVIUM_SEC_REQUIRE_CHECKSUMS=1` | `security.require_checksums` | off |
| Require signed registries | `NOVIUM_SEC_REQUIRE_SIGNATURES=1` / `NOVIUM_REQUIRE_SIGNATURE=1` | `security.require_signatures` | off |
| Offline only | `NOVIUM_OFFLINE=1` | `security.offline_only` | off |
| Max archive bytes | `NOVIUM_MAX_DOWNLOAD_BYTES` | `security.max_archive_bytes` | 8 GiB |
| Disable audit log | `NOVIUM_SEC_NO_AUDIT=1` | — | audit on |

## Trust and signatures

- The TOFU trust store becomes **locked** as soon as a key or publisher is
  explicitly pinned (`nupm trust add`, `--publisher-key`). After that, unknown
  keys/publishers are refused instead of being auto-pinned — an attacker cannot
  invent a publisher name to bootstrap trust.
- `--require-signature` without a trust store now fails closed.
- Checksum comparison uses `hmac.compare_digest`.
- A URL install verifies any checksum declared inside the archive against the
  real downloaded bytes and never stores the declared value blindly.
- `--frozen` refuses a lockfile with missing/empty checksums.
- Cached packages are re-hashed against their recorded `contentHash` on read;
  tampered cache entries become misses.
- Cached resolution plans are re-validated against the freshly loaded index
  before use, so a planted plan cannot inject arbitrary URLs or checksums.

## Path and filesystem safety

- `guard.safe_resolve()` rejects absolute/drive paths, `..` traversal and any
  symlink component under the base directory.
- Parallel download destinations are derived from a SHA-256 of the package key
  — user-controlled names never become path segments.
- Cache destinations are cleared even when they are dangling symlinks;
  content-store hardlinking refuses to write through a symlink.
- Cache archives reject symlink members and validate hardlink targets; the
  Windows installer now validates tar members on Python 3.10/3.11 too (the
  `data` filter only exists on 3.12+).
- Cache GC scans references while holding the cache lock (no TOCTOU with installs).
- Cache/ledger directories get `0700`/`0600` permissions on POSIX.

## Credentials and generated scripts

- Registry credentials are only sent to the configured registry host and are
  stripped on HTTP redirects.
- All error output passes through `guard.redact()`: bearer tokens,
  `TOKEN=...`/`PASSWORD=...` assignments and `https://user:pass@host` URLs are
  masked.
- Generated activation scripts use single-quoted PowerShell literals (no `$`
  expansion), shell-escaped POSIX messages, and cmd-safe escaping; `project`
  names from untrusted manifests cannot inject commands.
- `nupm shell init --env` only accepts `[A-Za-z_][A-Za-z0-9_]*` variable names.
- cmd.exe `%VAR%`/`!VAR%` expansion characters are rejected in extra run args.

## Audit log

Installs, self-updates and other sensitive events are appended to
`~/.novium/audit.log` as a hash-chained JSONL: every record contains the hash
of the previous record, and all fields are redacted. Tampering with any record
breaks the chain. Use `guard.verify_audit()` (or the library API) to check it;
set `NOVIUM_SEC_NO_AUDIT=1` to disable recording.

## Self-update

The registry checksum is treated only as an availability signal. NUPM does not
claim to download a verified artifact: reinstalling the local checkout requires
`NOVIUM_SELF_UPDATE_LOCAL=1` and a non-world-writable source tree. The previous
behaviour (silently `pip install -e` from whatever directory happened to be
present) is gone.

## Task trust

Commands declared in `novium.json` or auto-detected from project files run with
`shell=True`. NUPM asks once per distinct command and remembers the decision in
`.novium/task-trust.json` (SHA-256 of the normalized command). Configure with
`task_policy` or `NOVIUM_TASK_POLICY`:

- `ask` (default) — prompt on first use, then remember allow/deny.
- `always` — run any task (for automation).
- `never` — deny all tasks.

`--yes` accepts a pending task; non-interactive contexts decline safely. Manage
the store with `nupm task trust|list|allow|deny|clear`.

## External managers

`--via pip|uv|cargo|go|apt` builds argv lists directly (never `shell=True`),
caps output, applies timeouts, and never automates `apt` without `--yes`.
Usage is recorded in the global ledger, so `nupm software list` shows which
external managers a machine uses.

## Residual risks

- The bootstrap installers use TLS with default certificate validation but do
  not verify a release signature/checksum; a compromised GitHub release is a
  supply-chain risk outside NUPM's own gates.
- `nupm b/r/t/lint` intentionally execute manifest-declared or auto-detected
  commands with `shell=True`, like `npm run`/`make`. Running tasks in a freshly
  cloned untrusted repository is equivalent to running its build scripts.
- Key ids are truncated to 64 bits (full public keys are also stored, so a
  collision alone cannot substitute a key).
