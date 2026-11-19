# Software accounting, recommendations & toolchain coordination (v1.2)

NUPM is the package manager for the Novium stack, but most projects also use
cmake, gcc, ninja, cargo, pip, uv, go and apt. This subsystem makes those tools
first-class citizens: it detects them, keeps records, recommends what is
missing or outdated, and lets them run with NUPM's isolated environment.

## Ledgers

| File | Scope | Contents |
|---|---|---|
| `~/.novium/installed.json` | machine-wide | detected tools, versions, paths, `used_by` projects, package summary |
| `<project>/.novium/installed.json` | per project | detected tools + NUPM-managed packages from `novium.lock.json` |

Both use a small JSON schema (`schema_version`, `updated_at`, `tools`,
`packages`, `projects`) and are written atomically. `NOVIUM_HOME` overrides the
global ledger location. `nupm software scan` refreshes them; successful
`nupm install` and every `build`/`run`/`test` plan also refresh them
automatically (detection results are cached for 30 seconds per process).

## Commands

Both `nupm` and `novium` expose these commands, including through the family
CLI (`nupm novium ...`):

| Command | Purpose |
|---|---|
| `software list [--json]` | show the global ledger |
| `software scan [--path DIR] [--json]` | detect tools and update both ledgers |
| `software recommend [--path DIR] [--registry URL] [--json]` | missing tools + upgrade suggestions |
| `toolchain detect [--json]` | probe tools on `PATH` right now (`--json` works before or after the action) |
| `toolchain list` | human-readable detection table |
| `toolchain exec --tool NAME [--path DIR] -- [args...]` | run a tool with the project's isolated env applied |
| `toolchain shims [--path DIR]` | create `cmake`, `cargo`, … wrappers in `.novium/toolchain/bin` |
| `toolchain recommend` | same recommendations, tool-focused output |

## Recommendations

- **Missing tools** are inferred from project files: `CMakeLists.txt` → cmake,
  gcc/ctest and ninja; `Cargo.toml` → cargo + rustc; `go.mod` → go;
  `pyproject.toml`/`setup.py` → python + pip (`uv.lock` → uv); `Makefile` → make.
  Each recommendation carries the reason and an install hint such as
  `apt install ninja-build` or `pip install uv`.
- **Upgrades** for NUPM-managed packages compare the locked version with the
  configured registry's newest version. External tools get a backend-appropriate
  manual hint (`apt upgrade`, `pip install --upgrade`, `rustup update`, …).

Nothing is installed automatically. apt is detection-only; NUPM will never
invoke `sudo` or change system packages.

## Working together continuously

`nupm toolchain shims` writes POSIX shell and `.cmd` wrappers for every detected
tool into `<project>/.novium/toolchain/bin`. Each wrapper sources the project's
`.novium/env/activate.sh` (or `activate.cmd`) before exec'ing the real binary,
and `EnvironmentManager.create()` prepends that directory to the environment's
`PATH`. Once active, invoking `cmake`, `cargo`, `pip`, `go`, etc. from the project
directory automatically uses NUPM's locked `PATH`/`PYTHONPATH` — so external
toolchains and NUPM packages stay in sync across builds, runs and tests.

Remove the wrappers by deleting `.novium/toolchain/` and running
`nupm env clean` (or `nupm env create` to regenerate activation scripts).
