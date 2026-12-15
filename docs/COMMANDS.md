# NUPM Command Reference (v1.2, archival)

> **This is the v1.2 reference and no longer lists every command.** The
> canonical current reference is [../COMMANDS.md](../COMMANDS.md) (v1.4), and
> `nupm help all` prints the full command list generated from the live
> parser. This file is kept for its exit-code and background notes.

- [Invoking NUPM](#invoking-nupm)
- [Global options](#global-options)
- [Tiny commands](#tiny-commands)
- [Command index](#command-index)
- [Project & manifest](#project--manifest)
- [Dependencies & install](#dependencies--install)
- [Inspection & diagnostics](#inspection--diagnostics)
- [Supply chain (SBOM, licenses, audit, signing)](#supply-chain)
- [Registry & publishing](#registry--publishing)
- [Cache](#cache)
- [Workspace](#workspace)
- [Environment & lockfile](#environment--lockfile)
- [Build / run / test / stress](#build--run--test--stress)
- [Shell integration & family CLI](#shell-integration--family-cli)
- [Exit codes](#exit-codes)

---

## Invoking NUPM

NUPM ships two launchers plus a per-folder shim:

| Launcher | Use |
| --- | --- |
| `python novium-upm.py <command> [args]` | run from the UPM folder; full surface |
| `nupm <command> [args]` | the same CLI once installed on `PATH` |
| `python nupm.py <command> [args]` | per-folder shim (the tiny commands) that walks up to find the UPM |
| `novium <action> [member]` | standalone **pure build/run/test/lint** runner — no package-management commands (see [Shell integration & family CLI](#shell-integration--family-cli)) |

All examples below use `nupm`; substitute `python novium-upm.py` if the console
script is not installed.

```
nupm [global options] <command> [command options] [arguments]
```

---

## Global options

These are accepted **before** the subcommand:

| Option | Description |
| --- | --- |
| `--registry URL\|PATH` | Override the registry for this invocation. Accepts an HTTP(S) URL or a local path (a file URL is derived automatically). |
| `--version` | Print `nupm <version>` and exit. |
| `-h`, `--help` | Show help for the CLI or a subcommand. |

The registry can also default from the `NOVIUM_REGISTRY` environment variable.

---

## Tiny commands

Memorable one-letter aliases, each auto-syncing dependencies first. They work in
**any** folder via the `nupm.py` shim.

| Command | Full form | What it does |
| --- | --- | --- |
| `i` | `install` | Sync/resolve dependencies into `novium.lock.json`. |
| `b` | `build` | Auto-sync deps → build (CMake/Cargo/Go/Python detected). |
| `r` | `run` | Auto-sync deps → build if needed → launch the app. |
| `t` | `test` | Run this folder's declared test task, else the stress suite (`--tier quick`). |
| `up` | `update` | Upgrade to the newest compatible versions. |
| `h` | `harden` | Security & consistency gate. |

---

## Command index

| Command | Group | Summary |
| --- | --- | --- |
| `init` | project | Create a `novium.json` manifest. |
| `manifest` | project | Validate / print the project manifest. |
| `add` | deps | Add and install a dependency. |
| `remove` | deps | Remove a dependency. |
| `install` / `i` | deps | Resolve and install all dependencies. |
| `sync` | deps | Re-synchronize dependencies with the lockfile. |
| `update` / `up` | deps | Update to newest compatible versions. |
| `upgrade` | deps | Alias for `update`. |
| `list` | inspect | List locked packages. |
| `search` | inspect | Search registries. |
| `tree` | inspect | Show the dependency tree. |
| `why` | inspect | Explain why a package is present. |
| `info` | inspect | Show details for a package. |
| `outdated` | inspect | Show newer matching versions. |
| `audit` | inspect | Manifest + lockfile coherence + advisories. |
| `doctor` | inspect | Cache, registry, toolchains, workspace checks. |
| `verify` | inspect | Verify installed packages vs. lockfile. |
| `clean` | inspect | Remove `.novium` artifacts. |
| `sbom` | supply chain | Emit a CycloneDX/SPDX SBOM. |
| `licenses` | supply chain | License inventory + policy gate. |
| `keygen` | supply chain | Generate an Ed25519 signing keypair. |
| `sign-index` | supply chain | Sign a local `registry.json`. |
| `trust` | supply chain | Manage the TOFU trust store. |
| `pack` | registry | Build a `.nupkg` archive. |
| `publish` | registry | Publish a package to a registry. |
| `prune` | maintenance | Remove packages not required by novium.json. |
| `config` | meta | Get, set, or list configuration values. |
| `export` | maintenance | Export project + locked packages to a tarball. |
| `import` | maintenance | Import a project export tarball. |
| `git` | maintenance | Cooperate with git (.gitignore, init, status). |
| `joke` | meta | Print a package-manager-themed joke. |
| `runtime` | meta | Manage Novium runtime toolchains (version manager). |
| `x` | meta | Run a package one-off without installing to the project. |
| `serve` | registry | Run the embedded HTTP registry. |
| `cache` | cache | Manage the global package cache. |
| `fetch` / `download` | download | Download files from file/http(s) URLs. |
| `fix` | maintenance | Diagnose and auto-repair common project issues. |
| `index` | download | Query a PyPI/crates.io package and translate its metadata. |
| `rollback` | maintenance | Revert to the previous install snapshot. |
| `bundle` | maintenance | Manage named package bundles (groups installed together). |
| `reinstall` | maintenance | Force re-download and re-install all locked packages. |
| `register-local` | sources | Register a local file/directory as a watched source. |
| `register-cloud` | sources | Register a cloud URL as a watched source. |
| `register` | sources | List, sync, or remove registered sources. |
| `workspace` | workspace | Multi-project workspace operations. |
| `export-c-deps` | build | Regenerate `.novium-cdeps.json`. |
| `lock` | lockfile | Deterministic lockfile utilities. |
| `env` | environment | Isolated environment management. |
| `b` / `build` | build | Build the current project. |
| `r` / `run` | build | Run the current project. |
| `t` / `test` | build | Run the declared test task, else the stress suite. |
| `stress` | build | Run the Universal Stress Framework. |
| `lint` | build | Run the project's declared `ecosystem.nupm.lint` task. |
| `ci` / `check` | build | One-shot project gate (sync→build→test→harden→lock→audit→sbom). |
| `self-update` / `up-self` | meta | Update NUPM itself. |
| `harden` / `h` | meta | Security & consistency gate. |
| `completion` | meta | Print a shell completion script (bash/zsh/powershell). |
| `novium` | meta | Forward `<args...>` to the full Novium family umbrella CLI. |
| `shell` | meta | Generate/install a shell init for Novium shims and `NOVIUM_*` env vars. |

---

## Project & manifest

### `nupm init`

Create a new `novium.json` manifest.

```
nupm init [name] [--kind KIND] [--edition EDITION] [--path DIR] [--force]
```

| Argument / option | Description |
| --- | --- |
| `name` | Package name (default: the directory name, lowercased with `-`). |
| `--kind` | One of `lang`, `cabi`, `model`, `dataset`, `crate`, `python`, `skill`, `hardware`, `workspace` (default `lang`). |
| `--edition` | Edition string (default `2024`). |
| `--path DIR` | Target directory (default `.`). |
| `--force` | Overwrite an existing `novium.json`. |

Writes `novium.json` with `version 0.1.0` and an MIT license. Fails if the file
exists and `--force` is not given.

### `nupm manifest`

Validate and summarize the project manifest.

```
nupm manifest [--path DIR] [--json]
```

| Option | Description |
| --- | --- |
| `--path DIR` | Directory holding `novium.json` (default `.`). |
| `--json` | Also print the canonical manifest JSON. |

Prints name/version/kind/edition, the dependency count, the stress-suite hook
and whether the `nupm` ecosystem hook is present. Exits non-zero if invalid.

---

## Dependencies & install

### `nupm add`

Add a dependency to `novium.json` and install it. Transactional: the manifest
and lockfile are written only after a successful resolve+install, so a failed
add leaves `novium.json` byte-for-byte unchanged.

```
nupm add <package-spec> [--no-source] [--jobs N] [--dry-run] [--json]
        [--offline] [--yes|-y] [--interactive|-I] [--missing-only]
        [--to PATH] [--from-file FILE] [--reinstall]
        [--require-signature] [--publisher-key B64]
```

| Argument / option | Description |
| --- | --- |
| `package-spec` | `[kind:]name[@version]`, a URL (`http://`, `https://`, `file://`), or `[kind:]name[@version]`. e.g. `cabi:runtime@1.0.0`, `math@^1.0`, or `https://example.com/pkg.nupkg`. |
| `--no-source` | Never build from source (binaries/wheels only). |
| `--jobs N` | Parallel fetch workers (default 8). |
| `--dry-run` | Resolve and print the plan without changing anything. |
| `--json` | Machine-readable JSON (with `--dry-run`). |
| `--offline` | Never touch the network; use the local cache only. |
| `--yes`, `-y` | Automatically install the closest suggested correction when a package is mistyped or missing, without prompting. |
| `--interactive`, `-I` | Show the resolved plan and ask for confirmation before installing. Prompts on typo corrections even without a TTY. |
| `--missing-only` | Skip packages already in the local cache; only fetch what's missing. |
| `--to PATH` | Install packages into `PATH/.novium/` instead of the default project store. Manifest and lockfile stay in the project directory. |
| `--from-file FILE` | Install multiple package specs, one per line, from this file. Lines starting with `#` are ignored. |
| `--reinstall` | Force re-download and re-install, bypassing the cache. |
| `--require-signature` | Refuse to install from an unsigned/untrusted registry. |
| `--publisher-key B64` | Pin an out-of-band Ed25519 public key. |

**Install from a URL.** `package-spec` can be a direct URL to a `.nupkg`
archive. NUPM downloads it, reads its metadata, and installs it:

```
nupm add https://example.com/packages/math-1.0.0.nupkg
nupm add file:///C:/Downloads/pkg.nupkg
```

If you mistype a package (`nupm add maths`) NUPM looks up close matches in the
registry/local cache and asks "Did you mean 'math'? Install it instead?" —
answer `y` (or pass `--yes`) and NUPM installs the corrected name and records
only that name in `novium.json`. If nothing is close enough, NUPM prints the
closest match and the command to run manually (`nupm install <name>` /
`nupm add <name>`).

Version conflicts are explained with the competing requirements and available
versions, so you know exactly which constraint to relax.

Every download is retried up to 3 times with backoff, so a flaky network or
registry ("ps acting up") won't fail a correctly-named package.

After every successful install, NUPM materializes `.novium/env/` which
prepends each installed package's `bin`/`Scripts` directory onto `PATH`. The
activation command for your detected shell is shown first:

```
Installed software is available on PATH (.novium/env):
  ...\.novium\packages\math\1.0.0\bin
Activate the environment to use it on PATH:
  cmd.exe:     ...\.novium\env\activate.cmd   (detected shell)
  PowerShell:  . ...\.novium\env\activate.ps1
  bash:        . ...\.novium/env/activate.sh
```

### `nupm remove`

Remove a dependency from all 8 dependency domains and re-sync.

```
nupm remove <package> [--dry-run] [--json] [--offline]
            [--require-signature] [--publisher-key B64]
```

`--dry-run` previews the removal without mutating the manifest.

### `nupm install` (alias `i`)

Resolve every declared requirement and install it, writing the deterministic
lockfile.

```
nupm install [--no-source] [--jobs N] [--dry-run] [--json] [--offline]
             [--frozen] [--yes|-y] [--interactive|-I] [--missing-only]
             [--to PATH] [--from-file FILE] [--reinstall]
             [--require-signature] [--publisher-key B64]
```

| Option | Description |
| --- | --- |
| `--frozen` | Install **verbatim** from the lockfile — no re-resolution. Fails if the manifest has drifted from the lock or a required artifact is not resolvable. |
| `--offline` | Never touch the network; only the local cache is consulted, failing loudly on a cache miss. |
| `--dry-run` / `--json` | Print the resolved plan without installing. |
| `--no-source` / `--jobs N` | Disable source builds / set parallel fetchers. |
| `--yes`, `-y` | Automatically install the closest suggested correction when a package is mistyped or missing, without prompting. |
| `--interactive`, `-I` | Show the resolved plan and ask for confirmation before installing. |
| `--missing-only` | Skip packages already in the local cache; only fetch what's missing. |
| `--to PATH` | Install packages into `PATH/.novium/` instead of the default project store. |
| `--from-file FILE` | Install multiple package specs, one per line, from this file. |
| `--reinstall` | Force re-download and re-install, bypassing the cache. |

**Install is registry-scoped, not a web search.** With no `--registry` configured
and no direct URL given, `nupm install` resolves only from the local cache and
the bundled offline registry — it will not go out to the internet to look up a
name. A bare name like `3.13.17` is treated as a package name (not a version),
so use `nupm i python@3.13.17` (or `nupm i python 3.13.17`) for a direct
toolchain download, or pass `--registry URL` / `--from-url` to fetch from a
remote source.

`--frozen --offline` together give a fully hermetic, reproducible install. Both
flags also honour the `NOVIUM_FROZEN` / `NOVIUM_OFFLINE` environment variables
(`1`/`true`/`yes`).

**Typo recovery.** When resolution fails because a package is missing or
misspelled, NUPM prints the error plus the closest match and the command to
run:

```
Package 'maths' not found ... Did you mean 'math'?
Do you wanna install this with the command: nupm install math
```

On a TTY it prompts to install the match; pass `--yes` to skip the prompt. The
mistyped name is never written to `novium.json`.

**PATH.** After every successful install (and on lockfile cache-hits) NUPM
materializes `.novium/env/`, which prepends each installed package's `bin` /
`Scripts` directory onto `PATH`. The activation command for your detected
shell is shown first, followed by the alternatives:

```
cmd.exe:     .novium\env\activate.cmd   (detected shell)
PowerShell:  . .novium\env\activate.ps1
bash:        . .novium/env/activate.sh
```

Then every installed tool is on `PATH` for that shell.

### `nupm sync`

Re-synchronize dependencies with the lockfile. Identical surface to `install`
(includes `--frozen`), intended as an idempotent "make reality match the lock".

```
nupm sync [--no-source] [--jobs N] [--dry-run] [--json] [--offline] [--frozen]
```

### `nupm update` (alias `up`) / `nupm upgrade`

Re-resolve to the newest versions satisfying the manifest constraints; optionally
target a single package.

```
nupm update [package] [--no-source] [--jobs N] [--dry-run] [--json] [--offline]
nupm upgrade [package] [--no-source] [--jobs N] [--dry-run] [--json] [--offline]
```

---

## Inspection & diagnostics

### `nupm list`

```
nupm list [--kind KIND] [--profile PROFILE] [--json]
```

List locked packages (kind, name, version, source). `--json` emits
machine-readable JSON.

### `nupm search`

```
nupm search [query] [--kind KIND] [--json]
```

Substring search over registry indexes (name/description/tags). With no query,
lists everything. `--json` emits `{"query": …, "results": […]}`.

**Search is registry-scoped, not a web search.** `nupm search` only looks at
the configured registry (`--registry URL` / `NOVIUM_REGISTRY`) or the local
cache. With no registry configured there is nothing to search, so you will see
"No packages matched ..." even for common names like `python`. To search the
internet you must point NUPM at a remote registry first.

### `nupm tree`

```
nupm tree
```

Print the dependency tree for the current project (from the lockfile), marking
direct dependencies. Prints a hint if nothing is locked.

### `nupm why`

```
nupm why <package>
```

Explain every reason a package is present: as a direct manifest dependency
and/or as a dependency of a locked package (with the requirement). Exits
non-zero if the package is not required.

### `nupm info`

```
nupm info <package> [--registry URL]
```

Show details for a cached package (kind, version, path, checksum, description,
license, dependencies). Falls back to the project lockfile entry if not cached.
With `--registry`, looks the package up in a remote/local registry index
instead, showing available versions and the latest. Exits non-zero if not
found.

### `nupm outdated`

```
nupm outdated [--workspace] [--json]
```

For each manifest requirement, compare the locked pin against the newest
satisfying version in the registry/cache and flag `UP-TO-DATE` or
`UPDATE AVAILABLE`. `--workspace` aggregates every workspace member under a
header per member; `--json` emits a machine-readable summary of all rows.

### `nupm audit`

Manifest validity + lockfile coherence + an **offline OSV-style advisory scan**
of every locked package.

```
nupm audit [--advisories FILE] [--no-vuln] [--json]
```

| Option | Description |
| --- | --- |
| `--advisories FILE` | Extra/override advisory records (a JSON list, or `{"advisories": [...]}`). |
| `--no-vuln` | Skip the vulnerability/advisory scan. |
| `--json` | Emit `{"problems": [...], "vulnerabilities": [...]}`. |

Ships a small bundled advisory set so it works with **no network**; extra records
also load from `NOVIUM_ADVISORIES`. Exits non-zero when problems or
vulnerabilities are found.

### `nupm doctor`

```
nupm doctor [--registry URL]
```

Report the cache root, cached-package count, registry reachability, the presence
of common toolchains (`cmake`, `ninja`, `go`, `cargo`, `node`, `python`) and the
resolved workspace. Exits non-zero if a provided registry is unreachable.

### `nupm verify`

```
nupm verify
```

Check installed packages against the lockfile: lockfile checksum coherence, the
presence of each package store, and per-package `.novium-package.json` checksum
matches. Exits non-zero on any issue.

### `nupm clean`

```
nupm clean [--all] [--software SOFTWARE]
```

Remove project artifacts. Default removes the package stores under `.novium/`;
`--all` also removes `.novium/` entirely plus `novium.lock.json` and
`.novium-cdeps.json`. `--software NAME` runs a workspace member's declared
`ecosystem.nupm.clean` task instead.

---

## Supply chain

### `nupm sbom`

Emit an SBOM derived from the deterministic lockfile.

```
nupm sbom [--path DIR] [--out FILE] [--format cyclonedx|spdx] [--workspace] [--timestamp]
nupm sbom --diff A B [--json]
```

| Option | Description |
| --- | --- |
| `--path DIR` | Project directory (default `.`). |
| `--out FILE` | Write to a file (default: stdout). |
| `--format` | `cyclonedx` (1.5, default) or `spdx` (2.3). |
| `--workspace` | Aggregate every workspace member into a single document. |
| `--timestamp` | Include a wall-clock timestamp (breaks byte-reproducibility). |
| `--diff A B` | Compare two SBOM sources (project dir, lockfile or SBOM file) and report `added`/`removed`/`changed` components. `--json` emits the diff; exits `1` on any difference. |

Output is byte-reproducible by default (the serial/nonce is a deterministic hash
of the pins). Members are linked from a workspace root under `--workspace`.

### `nupm licenses`

License inventory for the project and every locked dependency, with a policy
gate.

```
nupm licenses [--path DIR] [--json] [--strict] [--allow A,B] [--deny X,Y]
```

| Option | Description |
| --- | --- |
| `--json` | Emit packages, `unknown` count, `policy` and `violations`. |
| `--allow A,B` | Allow-list; anything else **including `UNKNOWN`** fails. |
| `--deny X,Y` | Fail on any listed license. |
| `--strict` | Fail if any component declares no license. |

Exits non-zero on any policy violation or (with `--strict`) unknown license.

A **versioned policy** can be committed alongside the project and is merged with
the CLI flags (CLI wins): either `.novium/policy.json` or a
`policy.licenses` object in `novium.json`, e.g.
`{"licenses": {"allow": ["MIT"], "deny": ["GPL-3.0-only"], "strict": true}}`.

### `nupm keygen`

```
nupm keygen [--out DIR]
```

Generate an Ed25519 keypair, writing `novium-signing.key` (keep secret) and
`novium-signing.pub`, and print the key id. Requires the `signing` extra (exits
`2` if `cryptography` is unavailable).

### `nupm sign-index`

```
nupm sign-index --key FILE [--registry-dir DIR] [--publisher NAME]
```

Sign a local `registry.json` in place. Requires `--key`. Atomic write.

### `nupm trust`

```
nupm trust list
nupm trust add    <publisher> <public-key>
nupm trust remove <publisher>
nupm trust rotate <publisher> <new-public-key>
```

Manage the TOFU trust store of pinned publisher keys. `rotate` is refused for an
unknown publisher (rotation can never silently bootstrap trust).

---

## Maintenance

### `nupm fix`

Diagnose and auto-repair common project issues: manifest/lockfile drift,
missing environment activation scripts, and stale resolution cache.

```
nupm fix [--path DIR] [--yes|-y]
```

| Option | Description |
| --- | --- |
| `--path DIR` | Project directory (default: `.`). |
| `--yes`, `-y` | Apply all fixes without prompting. |

Without `--yes`, NUPM lists the issues found and asks for confirmation before
applying them.

### `nupm rollback`

Revert to the previous install snapshot. On every successful install, NUPM
saves `novium.lock.json` and `novium.json` to `.novium/lockfile.prev.json` and
`.novium/manifest.prev.json`. `rollback` restores them and re-installs to
match.

```
nupm rollback [--path DIR] [--yes|-y]
```

| Option | Description |
| --- | --- |
| `--path DIR` | Project directory (default: `.`). |
| `--yes`, `-y` | Apply rollback without prompting. |

### `nupm reinstall`

Force re-download and re-install all locked packages, bypassing the cache.
Useful when a package was corrupted or you want a clean reinstall from the
lockfile.

```
nupm reinstall [--path DIR] [--registry URL] [install flags]
```

`reinstall` accepts all `nupm install` flags (`--offline`, `--no-source`,
`--jobs`, etc.).

### `nupm bundle`

Manage named bundles — groups of packages installed together. Bundles are
stored in `.novium/bundles/<name>.json` and can contain any package spec,
including URLs.

```
nupm bundle create <name> <spec>... [--force]
nupm bundle list [--path DIR]
nupm bundle install <name> [--path DIR] [install flags]
nupm bundle remove <name> [--path DIR] [--yes|-y]
```

| Command | Description |
| --- | --- |
| `create <name> <spec>...` | Create a bundle with the given package specs. Use `--force` to overwrite. |
| `list` | List all bundles and their packages. |
| `install <name>` | Install every package spec in the bundle. Accepts install flags. |
| `remove <name>` | Remove a bundle. Pass `--yes` to skip confirmation. |

Example:

```
# Create a bundle with a URL and a registry package
nupm bundle create webstack \
    https://example.com/packages/runtime-2.0.0.nupkg \
    math@^1.0

# Install everything from the bundle
nupm bundle install webstack

# List all bundles
nupm bundle list
```

---

## Downloader

### `nupm fetch` (alias `download`)

```
nupm fetch URL [URL ...] [-o OUT] [--checksum HEX | --sha256 HEX]
                          [--algo ALGO] [--jobs N] [--timeout SECS]
                          [--max-bytes BYTES] [--no-resume] [--stdout] [--json]
```

Stream files from `file://`, `http://` and `https://` sources — the low-level
primitive under every ecosystem handler. With one URL, `-o` is the destination
file (default: the URL basename). With several URLs, `-o` is a target directory
(default: `.`) and downloads run in parallel (`--jobs`, default 4).

- `--checksum HEX` / `--sha256 HEX` verify the digest; `--algo` selects the
  algorithm (`sha256` default; also `sha512`, `sha1`, `md5`, `blake2b`).
- Verification happens **before** the destination is published, so a mismatch
  fails closed (exit `1`) and never leaves a bad file behind.
- Downloads resume automatically from a `<dest>.part` sidecar using an HTTP
  `Range` request; the response `ETag`/`Last-Modified` is stored in a
  `<dest>.part.meta` sidecar and replayed as `If-Range`, so a changed remote
  object is re-fetched instead of being spliced onto a stale partial. Pass
  `--no-resume` to start clean. The partial is renamed atomically on success.
- Transient failures (network errors, `5xx`, `408`/`429`) retry with backoff;
  non-retryable `4xx` statuses fail fast (exit `1`).
- `--max-bytes` bounds each file (default `NOVIUM_MAX_DOWNLOAD_BYTES`, else
  unlimited); `--timeout` is per-attempt seconds (default 30).
- `--stdout` streams a single URL to standard output; `--json` emits
  `[{"url","path","size","digest","ok"}]`. When a `--checksum`/`--sha256` is
  combined with `--stdout`, the payload is spooled to a temporary file (bounded
  by `--max-bytes`) and verified **before** anything is written, so a mismatch
  exits `1` having emitted no unverified bytes. `--checksum` with multiple URLs
  is rejected (exit `2`).

### `nupm index`

```
nupm index {pypi|crates} NAME [--version V] [--no-deps] [--all] [--json]
```

Query an upstream ecosystem index and print the package's metadata translated
into a NUPM registry entry (kind, source URL, sha256, dependencies, and — for
wheels — a platform-tagged `artifacts` list). `pypi` uses the PyPI JSON API;
`crates` uses the crates.io API (`--no-deps` skips its second dependency
request). `--version` pins a release (default: latest — the SemVer maximum for
crates). `--all` lists every published version instead. PEP 508 environment
markers are evaluated for the running host, so foreign-platform and
`extra == ...` requirements are dropped. Mirrors are supported via
`NOVIUM_PYPI_URL` / `NOVIUM_CRATES_URL`. Exits `1` when the package cannot be
fetched.

---

## Registry & publishing

### `nupm pack`

```
nupm pack [path] [--out DIR]
```

Build a redistributable `.nupkg` from `path` (default `.`) and print its sha256.

### `nupm publish`

```
nupm publish [path] [--key FILE] [--publisher NAME]
```

Publish a package to a registry (global `--registry`, default
`~/.novium/local-registry`). `--key` signs the archive; `--publisher` requires
`--key`.

### `nupm prune`

Remove packages from the lockfile and store that are no longer required by
`novium.json` (like `npm prune` or `cargo remove --unused`).

```
nupm prune [--path DIR] [--dry-run] [--yes|-y] [--json]
```

| Option | Description |
|--------|-------------|
| `--path DIR` | Project directory (default: `.`) |
| `--dry-run` | Report what would be pruned without removing anything |
| `--yes`, `-y` | Apply prune without prompting |
| `--json` | Emit machine-readable JSON |

### `nupm config`

Get, set, or list NUPM configuration values. Config is resolved in priority
order: CLI flags / env vars > `NOVIUM_CONFIG` env var > `./nupm.conf`
(project-local) > `~/.config/nupm/nupm.conf` (XDG) >
`~/.novium/nupm.conf` (legacy).

```
nupm config list [--json]
nupm config get <key>
nupm config set <key> <value>
```

Known keys: `registry`, `jobs`, `graceful`, `cache_dir`, `offline`,
`require_signature`, `publisher_key`.

### `nupm export`

Export a project's manifest, lockfile, and every locked package under
`.novium/` into a portable tarball for air-gapped or offline deployment.

```
nupm export [--path DIR] [--out FILE] [--dry-run] [--json]
```

On the target machine, restore with `nupm import <archive>`.

### `nupm import`

Import a project export tarball created by `nupm export`. Restores
`novium.json`, `novium.lock.json`, and all locked packages into the project
directory, then runs `nupm install` to materialize the environment.

```
nupm import <archive> [--path DIR] [--registry URL] [--dry-run] [--json]
```

### `nupm git`

Cooperate with git: manage `.gitignore`, initialize a repository, and check
the tracking status of Novium files.

```
nupm git ignore [--path DIR]
nupm git status [--path DIR]
nupm git init [--path DIR]
```

| Action | Description |
|--------|-------------|
| `ignore` | Append Novium entries (`.novium/`, `vendor/`, `dist/`, `*.nupkg`) to `.gitignore` so generated artifacts stay out of version control. |
| `status` | Show whether `novium.json`, `novium.lock.json`, `.novium/`, `vendor/`, and `dist/` are tracked, ignored, or untracked in the current git repository. |
| `init` | `git init` the project (if not already a repo), add Novium `.gitignore` entries, and commit `novium.json` + `.gitignore`. |

It is good practice to commit `novium.json` and `novium.lock.json`, and to
ignore `.novium/` (the local package store), `vendor/`, and `dist/`.

### `nupm joke`

Print a package-manager-themed joke. Because even package managers need a
sense of humor.

```
nupm joke
```

Set ``NOVIUM_TROLL=1`` (or ``1``/``true``/``yes``) to make some error messages
append a random joke — because nothing says "dependency resolution failed"
like a good dad joke.

### `nupm runtime`

Version manager for Novium runtime toolchains (novium-lang, novium-runtime,
novium-compiler, novium-emulator). Runtimes are versioned, content-addressed,
and one is marked active so `nupm r` / `nupm b` resolve against it.

```
nupm runtime install <name>@<version> <path|url> [--kind KIND] [--active]
nupm runtime list [--active]
nupm runtime use <name>@<version> [--kind KIND]
nupm runtime current
nupm runtime remove <name>@<version> [--kind KIND]
```

| Action | Description |
|--------|-------------|
| `install` | Copy a local runtime directory or download a URL archive into `~/.novium/runtimes/<kind>/<name>/<version>`. |
| `list` | List installed runtimes; `*` marks the active one. |
| `use` | Set the active runtime. |
| `current` | Show the active runtime, its checksum, and install time. |
| `remove` | Uninstall a runtime and clear the active marker if needed. |

### `nupm x`

Run a package one-off without installing it to the project or touching
`novium.json` / `novium.lock.json`. The package is resolved and fetched into a
temporary directory, then its entrypoint is executed with the supplied args.

```
nupm x <package-spec> [<args>...] [--registry URL]
```

Useful for trying a package, running a code generator, or executing a CLI tool
without adding a dependency.

### `nupm serve`

```
nupm serve [--dir DIR] [--host HOST] [--port PORT] [--upnp]
```

Run the embedded HTTP registry over `DIR` (default
`~/.novium/local-registry`), on `127.0.0.1:8900` by default. `--upnp`
best-effort maps the port on your router (UPnP IGD, 1 h lease) so clients
outside the LAN can connect; without UPnP it falls back to LAN-only.

### `nupm dev-tools`

```
nupm dev-tools [--yes] [--jobs N] [--offline]
```

Install the llama.cpp + Rust toolchain components with per-component
progress, in parallel. `--offline` (or `NOVIUM_OFFLINE=1`) reuses the local
component cache with integrity checks and performs no network access;
aliases: `dev`, `llama`.

### `nupm share`

```
nupm share serve|list|pull|push [PEER] [NAME] [--dir DIR] [--host HOST]
           [--port PORT] [--token TOKEN] [--allow-upload] [--upnp]
```

LAN file sharing over HTTP. `serve` exposes plain files directly under
`--dir` (loopback by default); `--upnp` maps the port for off-LAN peers.
`list`/`pull`/`push` talk to a peer `host[:port]`; `--token` (or
`NOVIUM_SHARE_TOKEN`) gates every endpoint.

### `nupm daemon`

```
nupm daemon start|stop|status
```

Control the persistent background server that keeps the CLI modules loaded
so warm commands stay fast. The daemon exits after
`NOVIUM_DAEMON_IDLE_SECONDS` of inactivity (default 900; `0` disables).

---

## Cache

### `nupm cache`

```
nupm cache list   [--kind KIND]
nupm cache clean   [--dry-run] [--all]
nupm cache verify  [--kind KIND]
nupm cache objects
nupm cache gc     [--dry-run]
nupm cache export --out FILE
nupm cache import FILE
```

| Action | Description |
| --- | --- |
| `list` | List cached packages (`--kind` filters). |
| `clean` | Empty the global cache. `--dry-run` previews without deleting; `--all` also removes downloaded archives and content objects. |
| `verify` | Re-hash every cached package **and** every content-addressed object; exits non-zero on corruption. |
| `objects` | Show content-addressed store stats (object count + size, hardlink-shared). |
| `gc` | Mark-and-sweep unreferenced objects and incomplete temp fetches; `--dry-run` previews. |
| `export` | Write a portable gzip tar of the package + object stores to `--out` (share or cache a warm cache). |
| `import` | Merge an exported archive into the cache (confined to the package/object stores; unsafe members are rejected). |

---

## Registered sources (live sync)

A *registered source* is a local file/directory (`--register-local`) or a cloud URL
(`--register-cloud`) that NUPM watches by content checksum. When the source
changes, `nupm register sync` re-installs it into every project that uses it, so
an edit to one file propagates everywhere it is referenced.

Registrations are stored in `~/.novium/registered-sources.json` (overridable via
`NOVIUM_REGISTRATIONS_DIR`).

### `nupm register-local <name> <path>`

Register a local file or directory as a watched source under ``name``. Computes
the initial content checksum so future edits can be detected.

```
nupm register-local mylib /home/user/libs/mylib
```

### `nupm register-cloud <name> <url>`

Register a cloud URL (HTTP/HTTPS) as a watched source under ``name``. The
artifact is downloaded and checksummed at registration time.

```
nupm register-cloud runtime https://example.com/packages/runtime-2.0.0.nupkg
```

### `nupm register <list|sync|remove>`

Manage registered sources:

* `list` — show every registered source, its kind, target, checksum, and how
  many projects use it.
* `sync` — for each registered source whose content changed since it was last
  synced, re-install it into all projects that use it, then record the new
  checksum. Exits non-zero if any source failed to propagate.
* `remove <name>` — drop a registered source.

```
nupm register list
nupm register sync
nupm register remove mylib
```

### How it works

1. `nupm register-local <name> <path>` (or `register-cloud`) records the source
   and its baseline checksum.
2. `nupm add <name>` installs from the live source and records that the project
   uses it (the manifest dependency stores `source` pointing at the live path/URL).
3. On every `nupm install`, NUPM evicts and reinstalls any registered source
   whose checksum changed, so the current project picks up the edit immediately.
4. `nupm register sync` propagates the change to **all** projects that use the
   source — this is what makes an edit "update everywhere".

Because the source is content-addressed and checksummed, unchanged sources are
never reinstalled, and sync is a no-op when nothing changed.

---

## Workspace

### `nupm workspace`

```
nupm workspace <status|audit|sync|build|graph> [--path DIR] [--profile PROFILE]
nupm workspace build [member] [--members A,B]
nupm workspace graph [--format dot|mermaid|json]
```

| Action | Description |
| --- | --- |
| `status` | List registered members with presence + version. |
| `audit` | Run the workspace contract/header audit. |
| `sync` | Link includes/libraries and regenerate `.novium-cdeps.json` across the workspace. |
| `build` | Build every member in dependency (topological) order; pass a `member` or `--members A,B` to build a subset (plus its prerequisite closure). Returns non-zero if any member fails. `--profile` defaults to `release`. |
| `graph` | Render the member dependency graph (`dot`, `mermaid`, or `json`). |

---

## Environment & lockfile

### `nupm env`

```
nupm env <create|show|activate|clean> [--path DIR] [--venv] [--dry-run]
nupm env run -- <command> [args...]
```

Manage an isolated `.novium/env/`.

| Action | Description |
| --- | --- |
| `create` | Materialize `env.json` + `activate.ps1`/`activate.sh`/`activate.cmd` (add `--venv` for a real Python venv, `--dry-run` to preview). |
| `show` | Print the environment descriptor. |
| `activate` | Print the activation commands. |
| `clean` | Remove the environment. |
| `run` | Execute `<command>` with the isolated environment applied; if none is materialized a derived one is used on the fly. Separate the command from NUPM flags with `--`. |

### `nupm lock`

```
nupm lock <verify|hash|show> [--path DIR]
```

| Action | Description |
| --- | --- |
| `verify` | Recompute checksums **and** the `contentHash`; exits non-zero on drift. |
| `hash` | Print the deterministic `contentHash`. |
| `show` | Print schema version, host markers (`platform`/`arch`/`python`), `generatedAt` and `contentHash`. |

---

## Build / run / test / stress

### `nupm b` (alias `build`)

```
nupm b [--profile release|debug] [--no-sync] [--software SOFTWARE]
```

Auto-sync dependencies (unless `--no-sync`) then build the current project with
the detected toolchain (CMake/Cargo/Go/Python). Also runs a self-update check.
`--software NAME` builds that workspace member (by key, folder name, or path)
instead of the current folder, so any component in the top-level workspace can
be built from one place (e.g. `nupm b --software runtime`). Before running a
member's declared command, a `nupm` shim is put on `PATH`, so commands that call
`nupm` (e.g. `nupm workspace build`) resolve even from a source checkout.

### `nupm r` (alias `run`)

```
nupm r [--no-sync] [--no-env] [--software SOFTWARE] [extra args.]
```

Auto-sync + build if needed, then launch the app. Runs inside `.novium/env`
isolation when present; `--no-env` disables it. `--software NAME` runs that
workspace member (by key, folder name, or path) instead of the current folder.
Extra args are passed through to the app (`--` separates flags), e.g.
`nupm run --software test-framework -- -d target`.

### `nupm t` (alias `test`)

```
nupm t [--tier quick|standard|ruthless|apocalypse] [--only SUBSTR] [--extra-args STR]
       [--software SOFTWARE]
```

Run this folder's declared `ecosystem.nupm.test` (or `stress`) task, falling back
to the stress suite (`nupm stress --tier quick`). `--software NAME` targets a
workspace member (by key, folder name, or path).

### `nupm lint`

```
nupm lint [--path DIR] [--software SOFTWARE]
```

Run the project's declared `ecosystem.nupm.lint` task (a no-op with a hint when
none is declared). `--software NAME` targets a workspace member.

### `nupm stress`

Run the Universal Stress Framework (`Novium Test framework/`).

```
nupm stress [--tier TIER] [--only LIST] [--path DIR] [--changed] [--base REF]
            [--reuse REPORT_JSON|auto] [--extra-args STR] [--software SOFTWARE]
```

| Option | Description |
| --- | --- |
| `--tier` | `quick` (default), `standard`, `ruthless`, `apocalypse`. |
| `--only` | Comma-separated suite substrings (default: this project's suite). |
| `--path DIR` | Project directory (default `.`). |
| `--changed` | Run only suites affected by working-tree changes (git). |
| `--base REF` | With `--changed`: diff against a ref instead of the working tree. |
| `--reuse` | Carry unexecuted suites from a cached report (`auto` = newest `stress-*.json`). |
| `--extra-args` | Extra args appended to `novium_stress`. |
| `--software` | Target a workspace member (by key, folder name, or path). |

### `nupm ci` (alias `check`)

One-shot project gate that runs the whole pipeline and reports a per-stage
verdict. Fails if any stage fails; `--json` emits `{"ok": …, "stages": […]}`.

```
nupm ci [--path DIR] [--json] [--tier TIER] [--offline] [--frozen]
        [--no-build] [--no-test] [--no-harden] [--no-audit] [--no-sbom]
        [--no-workspace]
```

| Stage | What runs |
| --- | --- |
| `sync` | Resolve + install + write the lockfile (honours `--offline`/`--frozen`). |
| `build` | The project's detected build task (skippable). |
| `test` | Declared `ecosystem.nupm.test` task, else the stress framework, else skipped. |
| `harden` | The security/lockfile/workspace gate. |
| `lock` | `contentHash` + checksum verification. |
| `audit` | Offline advisory scan of the locked packages. |
| `sbom` | SBOM generation + component count. |

### `nupm completion`

```
nupm completion <bash|zsh|powershell>
```

Print a shell completion script. Install it by sourcing/redirecting to your
shell's completion location (e.g. `nupm completion bash > /etc/bash_completion.d/nupm`).

### `nupm export-c-deps`

```
nupm export-c-deps
```

Regenerate `.novium-cdeps.json` for the C/C++ toolchain from the lockfile.
Libraries are discovered across `.so`/`.dylib`/`.dll`/`.a`/`.lib` link names
(`schema_version` `1.1`), and generated `pkg-config` files are listed under
`pkgconfig_dirs`.

---

## Meta

### `nupm self-update` (alias `up-self`)

```
nupm self-update
```

Upgrade NUPM itself from a registry release that is semver-well-formed **and**
sha256-signed. Honours `NOVIUM_OFFLINE`.

### `nupm harden` (alias `h`)

```
nupm harden [--path DIR] [--no-workspace]
```

Security & consistency gate: audits the manifest, lockfile, declared commands,
package cache and workspace contracts (and validates the in-tree IaC). Fails on
CRITICAL/HIGH findings.

---

## Shell integration & family CLI

### `nupm novium <args...>`

Forward arguments to the **full Novium family umbrella CLI** (`nupm.family`). This
is where the broader family-management surface lives — `list`, `i` (install),
`runtime install`, `use`, `b`, `t`, `lint`, `doctor`, and friends.

```
nupm novium <args...> [--stack DIR] [--dry-run]
```

| Option | Description |
| --- | --- |
| `--stack DIR` | Workspace root (default: discover `novium.workspace.json`). |
| `--dry-run` | Print the delegated `nupm` command without running it. |

Everything after `novium` is passed through to the family CLI unchanged:

```
nupm novium list
nupm novium i runtime          # install a family member
nupm novium runtime install lang@1.2.0 <path|url>
nupm novium use runtime@1.2.0
nupm novium doctor
```

The standalone `novium` console script is now a **pure build/run/test/lint
runner** — it intentionally exposes only the day-to-day dev loop (`build`/`b`,
`run`/`r`, `test`/`t`, `lint`/`lint`, optionally targeting a workspace member),
with no package-management commands. All other family actions are reached via
`nupm novium ...`.

### `nupm shell init <powershell|pwsh|bash|zsh> [--install] [--env NAME=VALUE] [--root DIR]`

Generate (or install) a shell-init snippet that takes control of the Novium
shims and the `NOVIUM_*` environment variables. In PowerShell the snippet defines
functions named `nupm`/`novium`/`novium-upm`, which outrank any executable of the
same name on `PATH`; on bash/zsh it defines equivalent shell functions. It also
sets the documented `NOVIUM_*` knobs and adds small `novium_env_*` helpers.

```
nupm shell init <powershell|pwsh|bash|zsh> [--install] [--env NAME=VALUE]
                [--root DIR] [--python EXE] [--profile FILE]
```

| Option | Description |
| --- | --- |
| `shell` | One of `powershell`, `pwsh`, `bash`, `zsh`. |
| `--install` | Insert the managed block into the shell profile instead of printing it. |
| `--env NAME=VALUE` | Set a `NOVIUM_*` env var in the snippet (repeatable; later values win; a bare `NAME` clears it). |
| `--root DIR` | Source checkout to route shims to (default: discover one, else use installed `PATH` shims). |
| `--python EXE` | Interpreter for checkout shims (default `python`). |
| `--profile FILE` | Profile target for `--install` (default: the per-user shell profile). |

Without `--install`, the snippet is printed to stdout (redirect it into your
profile yourself). With `--install`, a `>>> nupm shell init >>>` / `<<< nupm shell
init <<<` managed block is inserted or replaced idempotently, so re-running after
an upgrade updates in place.

```
nupm shell init powershell                                   # print the snippet
nupm shell init pwsh --install                               # append to $PROFILE
nupm shell init powershell --env NOVIUM_TARGET=novium_n1 --install
nupm shell init bash >> ~/.bashrc
```

---

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success / clean. |
| `1` | A problem was found (audit/licenses/gc-violation, verify failure, drift under `--frozen`, cache miss under `--offline`, missing package, unreachable registry). |
| `2` | Usage error or a missing optional dependency (e.g. `cryptography` for signing commands). |
| `130` | Interrupted (Ctrl-C). |

Generic errors raised inside a command are caught by the CLI and reported as
`nupm: error: <message>` with exit code `1`.
