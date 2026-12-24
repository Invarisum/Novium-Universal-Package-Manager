# Release runbook — stable v1.4-l2

The 9pm GMT+8 stable push is three commands. Everything else (installers,
brew/choco/deb artifacts, SHA256SUMS, GitHub Pages registry) is automated by
the existing workflows.

<!-- three commands to ship, three hours to recover if you skip the tests -->

## 1. Bump versions (one command)

```bash
python scripts/prepare_stable.py --commit
```

Bumps `pyproject.toml`, `pixi.toml`, `nupm/__init__.py` and `novium.json` to
`1.4-l2`, validates tag `v1.4-l2` against the version, and commits. Working tree
must be clean (everything up to this point is already on `main`).

## 2. Tag and push

```bash
git tag v1.4-l2
git push origin main v1.4-l2
```

The release workflow validates `v1.4-l2` ↔ `1.4-l2`, builds the Windows setup
EXE (with embedded VERSIONINFO), portable EXEs, Linux/macOS tarballs, the
Debian `.deb`, the Homebrew formula (real URL + SHA-256), the Chocolatey
`.nupkg`, and `SHA256SUMS` — then publishes the GitHub release. This first
stable release also creates GitHub's `/latest` endpoint, which the one-line
installers already resolve.

## 3. Verify

- `gh run watch` on the release workflow (Windows build → bundle → publish).
- `nupm --registry https://invarisum.github.io/Novium-Universal-Package-Manager/registry.json search chrome`
  still lists the hosted registry (Pages redeploys only when `registry/**`
  changes — the version bump does not touch it).
- Fresh shell: `iwr -useb <latest>/install.ps1 | iex` then `nupm --version`
  → `nupm 1.4-l2`.

## Notes

- `winget/nupm/1.4-l2.yaml` (the winget-pkgs submission) points at the
  released `v1.4-l2` `nupm-setup.exe` and its published SHA-256 (the beta
  `1.4.0b3.yaml` remains as a historical worked example).
- If any CI leg hits a macOS-arm64 runner-capacity cancellation, re-run the
  failed jobs (`gh run rerun <id> --failed`) — capacity, not code.
- After the release: `py -m pip install -e .` on this machine already points
  at the repo, so the locally installed CLI stays current with `git pull`.
