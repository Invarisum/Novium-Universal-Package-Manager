# CI on the self-hosted runner

Both workflows use `runs-on: self-hosted`. A **single** runner instance runs
only one job at a time, so when several runs are triggered (for example by
force-pushing a tag) jobs sit in `Queued` even though the runner shows Idle.

## Running jobs in parallel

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

The self-hosted runner is Windows and does **not** require bash. All workflow
steps use `shell: powershell`; the POSIX installer syntax check is skipped on
Windows.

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
