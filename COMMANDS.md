# NUPM command reference (v1.4)

This is the complete command reference. For installation and first steps see
[README.md](README.md); native package-manager channels (apt/brew/choco/RPM/
Arch) and uninstalling are covered in [docs/INSTALL.md](docs/INSTALL.md); for
output/UX conventions see [docs/UX.md](docs/UX.md).

```
nupm [global flags] <command> [options]
```

## Global flags

| Flag | Meaning |
|------|---------|
| `--registry URL` | Registry URL or local path override |
| `--version`, `-V` | Print the NUPM version |
| `--quiet` | Only essential output |
| `--json` | Machine-readable output where supported |
| `--yes`, `-y` | Accept confirmation prompts |
| `--dry-run` | Preview without changing anything — accepted by **every** command |
| `--non-interactive` | Never prompt; decline safely |
| `--verbose` | Extra context / tracebacks |
| `--explain` | Security/policy context for decisions and failures |

Global flags go **before** the command, e.g. `nupm --yes setup`.
`--dry-run` also works **after** any command (`nupm clean --dry-run`,
`nupm uninstall math --dry-run`, `nupm lock create --dry-run`, …): mutating
commands print a `[dry-run] would …` plan and change nothing; read-only
commands simply accept the flag. Install-family commands additionally honor
`--json` with `--dry-run` for a machine-readable plan.

---

## 1. Getting started / onboarding

| Command | Purpose |
|---------|---------|
| `nupm setup` | Scan a fresh PC, install missing tools with approval, register NUPM globally |
| `nupm onboard` | Alias for `setup` |
| `nupm bootstrap` | Alias for `setup` |
| `nupm dev-tools` | Install llama.cpp + dev toolchain with per-component progress (`--yes`, `--jobs N`, `--offline` cache-only); aliases `dev`, `llama` |
| `nupm quickstart` | Friendly first-run check: manifest, tools, next steps |
| `nupm daemon [start\|stop\|status]` | Control the persistent server used by the native fast client |
| `nupm explain [command]` | Policy, audit history and tool recommendations |
| `nupm benchmark` | Startup/latency medians and install verify throughput → ETA |

`setup` options: `--global` (machine-wide), `--yes`, `--dry-run`, `--json`,
`--only python,git,…`, `--with-optional`, `--shell A,B`, `--no-register`,
`--simulate-fresh` (verify the blank-machine plan without changing anything).

### Installing with NUPM's own engine

```bash
nupm i python 3.13.2                  # pinned external tool
nupm i python@3.13.2                  # equivalent
nupm i uv 0.5.0
nupm i --global cmake                 # machine-wide launchers

# Any tool from a direct URL (no recipe needed):
nupm i --from-url https://example.com/tool-2.0-win.zip \
       --name tool --exe bin/tool.exe --archive zip --version 2.0 --sha256 <hex>

# Show download options found on a page, then pick one:
nupm i --from-page https://example.com/downloads --list
nupm i --from-page https://example.com/downloads --pick 2
```

`install`/`i` options for engine installs: `--from-page URL`, `--pick N`,
`--list`, `--from-url URL`, `--name NAME`, `--exe PATH` (repeatable),
`--archive zip|tar.gz|tgz|tar.bz2|tar.xz|none`, `--sha256 HEX`,
`--version VER`, `--global`.

---

## 2. Project & workspace

| Command | Purpose |
|---------|---------|
| `nupm init [name]` | Create a `novium.json` manifest (`--kind`, `--edition`, `--path`, `--force`) |
| `nupm new <template> [name]` | Scaffold from `lang`, `python`, `cabi`, `rust`, `workspace` (`--list`, `--force`) |
| `nupm manifest` | Validate or print the project manifest (`--json`) |
| `nupm workspace <action>` | `status`, `audit`, `sync`, `install`, `build`, `graph`, `link` |
| `nupm novium <args>` | Full Novium family CLI (list, toolchain install, use, current, …) |
| `nupm git <action>` | Cooperate with git: `ignore`, `status`, `init` |
| `nupm env <action>` | Isolated environments (see §4) |

---

## 3. Dependencies & resolution

| Command | Purpose |
|---------|---------|
| `nupm add <spec>` | Add and install a dependency (`[kind:]name[@version]`, URL, `--editable`) |
| `nupm i <spec>` | Alias for `install`; with a spec, adds + installs |
| `nupm install` / `sync` | Resolve and install all declared dependencies, write the lockfile |
| `nupm update` / `up` / `upgrade` | Update dependencies to newest compatible versions (`--bump`) |
| `nupm reinstall` | Force re-download/re-install all locked packages |
| `nupm remove <pkg>` | Remove a dependency and re-sync |
| `nupm uninstall <pkg>` | Remove a package from the store only |
| `nupm rollback` | Revert to the previous install snapshot |
| `nupm list` | List installed packages (`--kind`, `--profile`, `--json`) |
| `nupm tree` | Display the dependency tree |
| `nupm why <pkg>` | Explain why a package is in the dependency graph |
| `nupm why-not <spec>` | Explain whether a version is installable here |
| `nupm outdated` | Show newer versions (`--digest`, `--json`) |
| `nupm search [query]` | Search registries (`--kind`, `--json`, `--via`) |
| `nupm info <pkg>` | Show package details |
| `nupm fetch` / `download` | Resumable, checksum-verified downloads (`--from`, `--json`, `--background`) |
| `nupm export-c-deps` | Generate `.novium-cdeps.json` for the C/C++ compiler |

Common install flags: `--no-source`, `--jobs N`, `--registry`, `--frozen`,
`--offline`, `--pin`, `--platform`, `--estimate`, `--background`.

---

## 4. Build, run, test & CI

| Command | Purpose |
|---------|---------|
| `nupm b` / `build` | Build the current project (auto-syncs deps first) |
| `nupm r` / `run` | Run the current project (auto-sync + build if needed) |
| `nupm t` / `test` | Run the declared or detected test task (else stress suite) |
| `nupm lint` | Run the declared lint task |
| `nupm ci` / `check` | One-shot gate: sync, build, test, harden, lock, audit, sbom |
| `nupm stress` | Universal Stress Framework (`--tier`, `--only`, `--changed`) |
| `nupm env <action>` | `create`, `show`, `activate`, `clean`, `run` |
| `nupm x <pkg> [args]` | One-off execution without touching the manifest |

---

## 5. Security, audit & repair

| Command | Purpose |
|---------|---------|
| `nupm doctor` | Check cache, registry, toolchains, PATH, PowerShell policy (`--repair`, `--fix`) |
| `nupm clean` | Remove `.novium` caches and link maps (`--all` also removes lockfiles; `--dry-run`, `--software <member>`) |
| `nupm harden` / `h` | Security & consistency gate |
| `nupm audit` | Audit manifest, lockfile and advisories (`--json`) |
| `nupm verify` | Verify installation and lockfile checksums |
| `nupm fix` | Diagnose and auto-repair common project issues |
| `nupm repair` | Verify and reinstall missing/corrupt locked packages |
| `nupm keygen` | Generate an Ed25519 signing keypair |
| `nupm sign-index` | Sign a local `registry.json` |
| `nupm trust <action>` | TOFU trust store: `list`, `add`, `remove`, `rotate` |
| `nupm sbom` | CycloneDX/SPDX SBOM from the lockfile (`--diff`) |
| `nupm licenses` | Dependency license inventory (`--allow`, `--deny`, `--strict`) |
| `nupm task <action>` | Task trust: `trust`, `list`, `allow`, `deny`, `clear` |
| `nupm plugin <action>` | `list`, `enable`, `disable`, `info` |

---

## 6. Registries, packages & sharing

| Command | Purpose |
|---------|---------|
| `nupm cache <action>` | `list`, `clean`, `verify`, `objects`, `gc`, `du`, `share`, `export`, `import` |
| `nupm bundle <action>` | Named bundles: `create`, `list`, `install`, `remove` |
| `nupm pack [path]` | Pack a directory into a `.nupkg` archive |
| `nupm publish [path]` | Publish a package to a registry (with signing) |
| `nupm serve` | Start a local HTTP package registry (`--upnp` maps the port on the router) |
| `nupm index <ecosystem> <pkg>` | Query PyPI/crates.io and translate metadata |
| `nupm register-local <name> <path>` | Watch a local file/directory source |
| `nupm register-cloud <name> <url>` | Watch a cloud URL source |
| `nupm register <action>` | `list`, `sync`, `watch`, `remove` |
| `nupm import <file>` | Restore a project export tarball |
| `nupm export` | Bundle project + locked packages into a tarball |
| `nupm vendor` | Materialize the locked tree into `./vendor` |
| `nupm prune` | Remove packages not required by the manifest |
| `nupm share <action>` | LAN file sharing: `serve` (`--upnp` for off-LAN peers), `list`, `pull`, `push` |

---

## 7. System, tooling & configuration

| Command | Purpose |
|---------|---------|
| `nupm software <action>` | `list`, `scan`, `recommend` (global + project ledger) |
| `nupm toolchain <action>` | `detect`, `list`, `exec`, `shims`, `recommend` |
| `nupm shell <action>` | `init`, `prompt` (PowerShell/bash/zsh integration) |
| `nupm config <action>` | `get`, `set`, `list` |
| `nupm profile <action>` | `list`, `show`, `remove` (`--global`) |
| `nupm runtime <action>` | `install`, `list`, `use`, `current`, `remove` |
| `nupm job <action>` | Background jobs: `list`, `status`, `cancel` |
| `nupm self-update` / `up-self` | Update NUPM itself (`--check`) |
| `nupm completion <shell>` | `bash`, `zsh`, `powershell` |
| `nupm lock <action>` | `verify`, `hash`, `show` |
| `nupm help [all]` | Full help (`nupm help all` lists every command) |

---

## 8. Fun / distractions

| Command | Purpose |
|---------|---------|
| `nupm joke` | Print a package-manager-themed joke |
| `nupm fun [action]` | `fortune`, `fact`, `quote`, `dadjoke`, `magic8ball`, `coinflip`, `ascii`, `roast`, `blame`, `excuse`, `timer`, `pomodoro`, `countdown`, `clock`, `list` |

---

## Aliases

`i` → `install`, `b` → `build`, `r` → `run`, `t` → `test`, `h` → `harden`,
`up` → `update`, `upgrade` → `update`, `sync` → install from lockfile,
`check` → `ci`, `download` → `fetch`, `onboard`/`bootstrap` → `setup`,
`up-self` → `self-update`, `dev`/`llama` → `dev-tools`.
