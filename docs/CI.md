# CI and release workflows

All workflows run on **GitHub-hosted** runners (no self-hosted runners):

| Workflow | Jobs |
|----------|------|
| `ci.yml` | `test` — `windows-latest` × Python 3.10–3.13; `test-windows-2022` — pre-11 generation (`windows-2022`, Server 2022), Python 3.13; `test-windows-arm64` — native `windows-11-arm`, Python 3.13 |
| `ci-linux.yml` | `ubuntu-latest` + `ubuntu-22.04` × Python 3.10–3.13, incl. e2e |
| `ci-macos.yml` | `macos-latest` × Python 3.10–3.13, incl. e2e |
| `release.yml` | Parallel `windows` / `unix` / `macos` / `assets` build jobs → single `release` publisher job |
| `pages.yml` | Publishes the static registry site to GitHub Pages |

Every test job runs: unit tests (excluding installers/e2e), ruff, mypy,
PowerShell-syntax validation (Windows jobs), coverage with a 95% floor,
deterministic-lockfile verification, the hardening gate, and the bundled
offline registry check. Linux/macOS jobs additionally run the e2e suite.

## Running jobs in parallel (self-hosted, optional)

Register multiple runner instances on the same machine, all with the same
`self-hosted` label. GitHub then distributes jobs across the pool:

```powershell
# From an Administrator PowerShell, in the repository root:
$token = "<token from Settings > Actions > Runners > New self-hosted runner>"
.\scripts\setup_multiple_runners.ps1 -Count 4 -Repo OWNER/REPO -Token $token
```

The script downloads the official runner package, extracts one copy per
instance, configures each with `--name novium-runner-N --labels self-hosted`,
and installs/starts each as an automatic Windows service. Re-running it is
idempotent (existing credentials and services are reused). To remove them:

```powershell
.\scripts\setup_multiple_runners.ps1 -Uninstall -Count 4
```

With 4 instances, `build-windows`, `build-unix` and `release` can run at the
same time, and matrix legs no longer queue behind each other.

## Preventing duplicate runs

`release.yml` has:

```yaml
concurrency:
  group: release-${{ github.ref }}
  cancel-in-progress: true
```

so a new push for the same tag cancels older runs. `ci.yml` has an equivalent
group per branch/PR.

## Shell assumptions

Windows jobs use `shell: powershell` for PowerShell-specific steps and the
default PowerShell for `run:` steps; POSIX jobs use bash. Workflow tests
enforce that no unconditional bash steps land on Windows runners.

## Fast commands

`scripts/build_accelerator.py` builds `nupm-fast.exe` when a C++ compiler is
available. The launcher calls it first:

- handles `--version`, typo correction and a few `joke`/`fun` commands natively;
- delegates every other command to a persistent `nupm daemon` over loopback
  TCP, so repeated commands avoid Python process startup;
- exits with code 3 when no daemon/native helper is available, falling back to
  the normal Python CLI.

Start the server manually with `nupm daemon start`; check it with
`nupm daemon status`.

## Caching

- `actions/cache@v5` caches the embeddable Python runtime used for bundling.
- `setup-python` caches pip downloads.
- `python scripts/build_windows_installer.py --cache` (or
  `NOVIUM_BUILD_CACHE=1`) reuses PyInstaller's work/spec directories.
