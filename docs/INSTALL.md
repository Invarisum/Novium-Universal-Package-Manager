# Installing NUPM — every native package-manager channel

NUPM ships native artifacts for the package manager you already use, so you
never need `curl | bash` unless you want to. All commands below download from
the [latest release](https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest);
every artifact has a SHA-256 in `SHA256SUMS`.

> *(pick one channel lah, you don't need all seven)*

## Debian / Ubuntu (apt)

Download the release `.deb` and install it with apt (this pulls in nothing
else — the package is self-contained):

```bash
curl -fLO https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/nupm_<version>_all.deb
sudo apt install ./nupm_<version>_all.deb
nupm --version
```

The package installs `/usr/share/nupm/` and `/usr/bin/nupm`, `novium`,
`novium-upm`. Remove it with `sudo apt remove nupm`.

## Homebrew (macOS / Linux)

Each release publishes a ready-to-use formula (`nupm.rb`) with the release
tarball URL and SHA-256 already filled in — no hand-editing:

```bash
curl -fLO https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/nupm.rb
brew install --formula ./nupm.rb
nupm --version
```

(To make `brew install nupm` work with no file at all, add a tap repository
that contains `Formula/nupm.rb` — `brew tap <user>/nupm <tap-url> && brew
install nupm`. Publishing to homebrew-core requires the project to gain
traction first and is not automated.)

## Chocolatey (Windows)

Each Windows release publishes `nupm.<version>.nupkg`. Its
`chocolateyInstall.ps1` downloads the released `nupm-setup.exe`, verifies its
SHA-256, and runs it silently (`--quiet`); the uninstaller invokes the setup
program's own `--uninstall`:

```powershell
curl.exe -fLO https://github.com/Invarisum/Novium-Universal-Package-Manager/releases/latest/download/nupm.<version>.nupkg
choco install nupm -s . -y
nupm --version
```

Publishing to the Chocolatey Community Repository needs a community account
and moderation; pointing `choco install` at your own hosted feed works with
the same `.nupkg`.

## RPM / Arch Linux

- RPM: `dist/unix/nupm.spec` — `rpmbuild -bb nupm.spec` against the release
  tarball.
- Arch: `dist/unix/PKGBUILD` — `makepkg -si` in the extracted source.

## Python / source

```bash
pip install -e .            # from a checkout
# or run directly:
python novium-upm.py --version
```

## One-liners (no package manager)

- Linux/macOS: `curl -fsSL <release>/install.sh | bash`
- Windows: `iwr -useb <release>/install.ps1 | iex`
- Windows EXE: download `nupm-setup.exe` and double-click.

## Uninstalling

- Project package: `nupm uninstall <pkg>` (removes it from the project store
  and lockfile; `--dry-run` previews, `--json` is machine-readable).
- NUPM itself:
  - script install → `install.ps1 -Uninstall` (Windows) or
    `./install.sh --uninstall` (Unix);
  - EXE install → `nupm-setup.exe --uninstall`;
  - apt → `sudo apt remove nupm`; Homebrew → `brew uninstall nupm`;
    Chocolatey → `choco uninstall nupm`.
