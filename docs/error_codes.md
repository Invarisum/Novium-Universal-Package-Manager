# NUPM codes: errors and success notices

Every surfaced code has the form **`X-XX`** — the `XzXX` pattern: `X`
is the category digit, `z` is the fixed `-` separator, and `XX` is the
specific case. Categories `1`-`5` are failures; category `0` covers
success/informational notices. The CLI prints the code, a one-line
inspection, a **fix route** (the small canonical recovery that always
works), and a link straight to the entry below. JSON consumers get the
same code in the `code` field.

| Category | Area |
|----------|------|
| `0` | success / informational (not a failure) |
| `1` | nupm core (manifest, lockfile, config, cache, CLI) |
| `2` | install (resolve, fetch, verify, handlers, winget) |
| `3` | network (DNS, TLS, HTTP, registry endpoints) |
| `4` | build/test (tasks, toolchains, compile, suites) |
| `5` | other (permissions, input, platform, limits) |

Quick index:

- [`0-01`](#0-01) — completed — nothing to do
- [`0-02`](#0-02) — served from local cache
- [`0-03`](#0-03) — completed with graceful skips
- [`0-04`](#0-04) — already up to date
- [`0-05`](#0-05) — dry-run plan only — no changes made
- [`1-01`](#1-01) — manifest not found
- [`1-02`](#1-02) — manifest validation failed
- [`1-03`](#1-03) — lockfile missing
- [`1-04`](#1-04) — lockfile integrity failed
- [`1-05`](#1-05) — lockfile drift
- [`1-06`](#1-06) — config invalid
- [`1-07`](#1-07) — unknown config key
- [`1-08`](#1-08) — usage error
- [`1-09`](#1-09) — unknown command
- [`1-10`](#1-10) — project store corrupt
- [`1-11`](#1-11) — cache metadata corrupt
- [`1-12`](#1-12) — unsupported package kind
- [`1-13`](#1-13) — manifest version unsupported
- [`1-14`](#1-14) — environment broken
- [`1-15`](#1-15) — daemon unavailable
- [`1-16`](#1-16) — workspace member missing
- [`1-17`](#1-17) — background job failure
- [`2-01`](#2-01) — resolution failed
- [`2-02`](#2-02) — package not found
- [`2-03`](#2-03) — version conflict
- [`2-04`](#2-04) — checksum mismatch
- [`2-05`](#2-05) — offline cache miss
- [`2-06`](#2-06) — backend delegate failed
- [`2-07`](#2-07) — handler failed
- [`2-08`](#2-08) — package metadata invalid
- [`2-09`](#2-09) — registry signature untrusted
- [`2-10`](#2-10) — publisher key mismatch
- [`2-11`](#2-11) — winget install failed
- [`2-12`](#2-12) — external tool install failed
- [`2-13`](#2-13) — download page unreadable
- [`2-14`](#2-14) — unsafe artifact path
- [`2-15`](#2-15) — post-install failed
- [`2-16`](#2-16) — uninstall failed
- [`2-17`](#2-17) — runtime toolchain failed
- [`2-18`](#2-18) — local source missing
- [`2-19`](#2-19) — install interrupted
- [`2-20`](#2-20) — insufficient space
- [`3-01`](#3-01) — network unreachable
- [`3-02`](#3-02) — TLS failure
- [`3-03`](#3-03) — HTTP error
- [`3-04`](#3-04) — timeout
- [`3-05`](#3-05) — registry unreachable
- [`3-06`](#3-06) — registry index malformed
- [`3-07`](#3-07) — signature material missing
- [`3-08`](#3-08) — proxy misconfigured
- [`3-09`](#3-09) — rate limited
- [`3-10`](#3-10) — transfer corrupted
- [`4-01`](#4-01) — build task failed
- [`4-02`](#4-02) — test task failed
- [`4-03`](#4-03) — lint task failed
- [`4-04`](#4-04) — build tool missing
- [`4-05`](#4-05) — no build task found
- [`4-06`](#4-06) — build system error
- [`4-07`](#4-07) — compile/link failure
- [`4-08`](#4-08) — test framework missing
- [`4-09`](#4-09) — stress framework missing
- [`4-10`](#4-10) — artifact missing
- [`4-11`](#4-11) — toolchain too old
- [`4-12`](#4-12) — unknown build target/profile
- [`5-01`](#5-01) — permission denied
- [`5-02`](#5-02) — file locked
- [`5-03`](#5-03) — disk full
- [`5-04`](#5-04) — interrupted
- [`5-05`](#5-05) — internal error
- [`5-06`](#5-06) — platform unsupported
- [`5-07`](#5-07) — optional dependency missing
- [`5-08`](#5-08) — invalid input
- [`5-09`](#5-09) — resource limit exceeded
- [`5-10`](#5-10) — disabled by policy

## 0-01

**completed — nothing to do** — the requested state already holds

Fix route: nupm status

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#0-01)

## 0-02

**served from local cache** — no network was used; artifacts came from the local cache

Fix route: nupm i   (later, without --offline, to refresh)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#0-02)

## 0-03

**completed with graceful skips** — transient failures were skipped; re-run to retry skipped units

Fix route: nupm i   (re-run retries the skipped units)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#0-03)

## 0-04

**already up to date** — everything matches the newest compatible versions

Fix route: nupm outdated   (to see what lies beyond your constraints)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#0-04)

## 0-05

**dry-run plan only — no changes made** — this was a preview; re-run without --dry-run to apply

Fix route: nupm i   (re-run without --dry-run to apply the plan)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#0-05)

## 1-01

**manifest not found** — no novium.json in this directory

Fix route: nupm init

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-01)

## 1-02

**manifest validation failed** — novium.json does not satisfy the manifest schema

Fix route: nupm manifest   (prints the offending field)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-02)

## 1-03

**lockfile missing** — no novium.lock.json in this project

Fix route: nupm install

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-03)

## 1-04

**lockfile integrity failed** — content hash or package checksums no longer match the lockfile

Fix route: nupm i --reinstall   (rebuilds everything from the lockfile)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-04)

## 1-05

**lockfile drift** — novium.lock.json is out of date with novium.json

Fix route: nupm install   (re-syncs and rewrites the lockfile)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-05)

## 1-06

**config invalid** — a nupm.conf file (or NOVIUM_CONFIG) failed to parse

Fix route: nupm config list   (shows the active file and candidates)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-06)

## 1-07

**unknown config key** — the configuration key is not part of the NUPM schema

Fix route: nupm config list   (lists every valid key)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-07)

## 1-08

**usage error** — arguments do not match the command's expected usage

Fix route: nupm help all

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-08)

## 1-09

**unknown command** — the subcommand does not exist

Fix route: nupm help all

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-09)

## 1-10

**project store corrupt** — the .novium directory has missing/corrupt metadata

Fix route: nupm clean   (then `nupm install` to rebuild)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-10)

## 1-11

**cache metadata corrupt** — the global cache entry lacks a readable .novium-package.json

Fix route: nupm cache clean   (then `nupm i --reinstall`)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-11)

## 1-12

**unsupported package kind** — the package kind is not one of the 8 manifest domains

Fix route: nupm help all   (lists the valid kinds)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-12)

## 1-13

**manifest version unsupported** — novium.json uses an edition this NUPM cannot read

Fix route: nupm self-update

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-13)

## 1-14

**environment broken** — the materialized .novium env is missing activation scripts

Fix route: nupm fix --yes

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-14)

## 1-15

**daemon unavailable** — the persistent fast-command server is not running or is stale

Fix route: nupm daemon start

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-15)

## 1-16

**workspace member missing** — a workspace member directory does not exist

Fix route: nupm workspace status

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-16)

## 1-17

**background job failure** — a queued background job ended in an error state

Fix route: nupm job list

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#1-17)

## 2-01

**resolution failed** — the dependency solver could not satisfy the requirements

Fix route: nupm why-not <pkg>@<ver>   (shows the blocking constraint)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-01)

## 2-02

**package not found** — no registry entry matches this package name

Fix route: nupm search <name>   (finds the correct package id)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-02)

## 2-03

**version conflict** — requested versions conflict across dependencies

Fix route: nupm why-not <pkg>@<ver>

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-03)

## 2-04

**checksum mismatch** — downloaded artifact hash does not match the recorded SHA-256

Fix route: nupm i --reinstall <pkg>   (re-downloads and re-verifies)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-04)

## 2-05

**offline cache miss** — --offline was set but the artifact is not in the local cache

Fix route: nupm i   (re-run without --offline to fetch)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-05)

## 2-06

**backend delegate failed** — the external package manager (pip/cargo/go/apt) reported an error

Fix route: nupm i --via <backend> <pkg>   (re-run to see the backend error)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-06)

## 2-07

**handler failed** — the package-kind handler crashed during install/post-install

Fix route: nupm i --reinstall <pkg>

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-07)

## 2-08

**package metadata invalid** — the registry entry is missing required fields (url/sha256/kind)

Fix route: nupm info <pkg>   (shows what the registry returned)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-08)

## 2-09

**registry signature untrusted** — the registry index is unsigned or fails signature verification

Fix route: nupm trust list   (then pin the publisher with `nupm trust add`)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-09)

## 2-10

**publisher key mismatch** — the index signature does not match the pinned publisher key

Fix route: nupm trust list

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-10)

## 2-11

**winget install failed** — the winget CLI returned a non-success exit code

Fix route: nupm i --via winget <id>   (re-run to see the winget error)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-11)

## 2-12

**external tool install failed** — installing directly from a vendor URL failed

Fix route: nupm i --from-page <url> --list   (verify the artifact list)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-12)

## 2-13

**download page unreadable** — no downloadable artifacts were found on --from-page

Fix route: nupm i --from-page <url> --list

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-13)

## 2-14

**unsafe artifact path** — the archive contains absolute paths or .. traversal (ZipSlip)

Fix route: nupm fetch <url>   (download manually to inspect the archive)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-14)

## 2-15

**post-install failed** — a post-install hook (env materialization, shims) failed

Fix route: nupm fix --yes

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-15)

## 2-16

**uninstall failed** — the package store/lockfile could not be updated

Fix route: nupm uninstall <pkg>   (re-run; check file locks)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-16)

## 2-17

**runtime toolchain failed** — installing a Novium runtime toolchain failed

Fix route: nupm runtime list   (check installed runtimes)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-17)

## 2-18

**local source missing** — an editable/local-path dependency does not exist on disk

Fix route: nupm manifest   (shows the offending path)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-18)

## 2-19

**install interrupted** — a previous install left partial state

Fix route: nupm repair --yes

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-19)

## 2-20

**insufficient space** — not enough free disk space for the download/extract

Fix route: nupm cache gc

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#2-20)

## 3-01

**network unreachable** — DNS resolution or the TCP connection to the host failed

Fix route: nupm doctor

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-01)

## 3-02

**TLS failure** — the TLS handshake or certificate chain failed verification

Fix route: nupm i --insecure <pkg>   (escape hatch; fix the store after)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-02)

## 3-03

**HTTP error** — the remote server answered with an HTTP error status

Fix route: nupm i   (re-run; transient server errors clear themselves)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-03)

## 3-04

**timeout** — the remote did not respond within the configured timeout

Fix route: nupm i   (re-run; downloads resume where they stopped)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-04)

## 3-05

**registry unreachable** — the configured registry endpoint could not be reached

Fix route: nupm doctor

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-05)

## 3-06

**registry index malformed** — registry.json is not valid JSON or has an unexpected shape

Fix route: nupm doctor

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-06)

## 3-07

**signature material missing** — the signed index has no signature block to verify

Fix route: nupm trust list

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-07)

## 3-08

**proxy misconfigured** — the configured proxy refused or failed the request

Fix route: nupm config list   (check proxy settings)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-08)

## 3-09

**rate limited** — the remote answered 429; wait and retry

Fix route: nupm i   (retry after a minute)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-09)

## 3-10

**transfer corrupted** — the byte stream ended early or failed mid-transfer

Fix route: nupm fetch <url>   (resumable re-download)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#3-10)

## 4-01

**build task failed** — the build command exited non-zero

Fix route: nupm b   (re-run to see the full compiler/build output)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-01)

## 4-02

**test task failed** — the test command exited non-zero

Fix route: nupm t   (re-run to see the failing suite)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-02)

## 4-03

**lint task failed** — the lint command exited non-zero

Fix route: nupm lint

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-03)

## 4-04

**build tool missing** — the build tool (cmake/cargo/go/...) is not on PATH

Fix route: nupm setup --yes

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-04)

## 4-05

**no build task found** — no declared or auto-detected build/run/test task

Fix route: nupm quickstart   (shows what was detected)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-05)

## 4-06

**build system error** — the build system failed during configure/generate

Fix route: nupm b   (re-run after fixing the build files)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-06)

## 4-07

**compile/link failure** — the compiler or linker reported errors

Fix route: nupm b

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-07)

## 4-08

**test framework missing** — the declared test runner is not installed

Fix route: nupm t   (prints the missing runner)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-08)

## 4-09

**stress framework missing** — Novium Test framework/universal_stress was not found

Fix route: nupm stress   (prints the expected location)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-09)

## 4-10

**artifact missing** — the expected build output was not produced

Fix route: nupm b

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-10)

## 4-11

**toolchain too old** — the toolchain version is below the required minimum

Fix route: nupm setup --yes

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-11)

## 4-12

**unknown build target/profile** — the --target/--profile does not match a known build configuration

Fix route: nupm toolchain recommend

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#4-12)

## 5-01

**permission denied** — the filesystem or OS refused the operation

Fix route: re-run the command elevated (sudo / Run as administrator)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-01)

## 5-02

**file locked** — another process holds a lock on the file

Fix route: close the other program, then re-run the command

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-02)

## 5-03

**disk full** — the filesystem reported no space left

Fix route: nupm cache gc

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-03)

## 5-04

**interrupted** — the operation was cancelled by the user (Ctrl-C)

Fix route: re-run the command

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-04)

## 5-05

**internal error** — an unexpected NUPM bug

Fix route: re-run with --verbose and report at github.com/Invarisum/Novium-Universal-Package-Manager/issues

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-05)

## 5-06

**platform unsupported** — this feature is not implemented on the current OS

Fix route: nupm doctor   (or use WSL / a supported OS)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-06)

## 5-07

**optional dependency missing** — an optional extra is not installed

Fix route: pip install 'novium-upm[signing]'

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-07)

## 5-08

**invalid input** — a URL, path or package spec is malformed

Fix route: nupm help all   (check the exact argument shape)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-08)

## 5-09

**resource limit exceeded** — a size/length/time limit configured for safety was hit

Fix route: nupm config list   (find and raise the relevant limit)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-09)

## 5-10

**disabled by policy** — config or trust policy disables this operation

Fix route: nupm config list   (and `nupm trust list`)

[Permalink](https://github.com/Invarisum/Novium-Universal-Package-Manager/blob/main/docs/error_codes.md#5-10)

---

This file is the companion catalog for the codes emitted by `nupm.errors`; when a coded error appears in the CLI it deep-links to the matching `## X-XX` heading here.
