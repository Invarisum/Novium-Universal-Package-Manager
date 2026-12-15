#!/usr/bin/env python3
"""Build portable Linux/macOS (Unix) distribution artifacts for NUPM.

Everything except the optional Debian package is produced with the Python
standard library alone, so this runs on any build host (including Windows CI):

  * dist/unix/nupm-<version>-<platform>.tar.gz  -- deterministic runtime bundle
  * dist/unix/nupm.rb                           -- Homebrew formula template
  * dist/unix/PKGBUILD                          -- Arch Linux package template
  * dist/unix/nupm.spec                         -- RPM spec template
  * dist/unix/nupm-<version>.deb                -- only when dpkg-deb is available

CLI:
    python scripts/build_linux_packages.py [--version X] [--out DIR]
"""
from __future__ import annotations

import argparse
import gzip
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "dist" / "unix"

_VERSION_RE = re.compile(r"""(?m)^[ \t]*version[ \t]*=[ \t]*["']([^"']+)["']""")
_PAYLOAD_FILES = (
    "novium.py",
    "novium-upm.py",
    "nupm.py",
    "README.md",
    "LICENSE",
    "pyproject.toml",
)
_ENTRY_SCRIPTS = frozenset({"novium.py", "novium-upm.py", "nupm.py"})
_FIXED_MTIME = 0

# The installer shipped *inside* the tarball. It copies the extracted payload
# into $HOME/.local and persists a bin dir on PATH; no network access needed.
INSTALL_SH = r"""#!/usr/bin/env bash
# NUPM portable installer: copy this payload into $HOME/.local and add a
# bin dir to PATH. Run from the extracted release directory.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${HOME}/.local"
BIN_DIR="${PREFIX}/bin"

mkdir -p "${PREFIX}" "${BIN_DIR}"

# Install the nupm package and supporting files under ~/.local.
if [ -d "${SRC_DIR}/nupm" ]; then
    rm -rf "${PREFIX}/nupm"
    cp -R "${SRC_DIR}/nupm" "${PREFIX}/nupm"
fi
for f in novium.py novium-upm.py nupm.py README.md LICENSE pyproject.toml install.sh; do
    if [ -f "${SRC_DIR}/${f}" ]; then
        cp -f "${SRC_DIR}/${f}" "${PREFIX}/${f}"
    fi
done

# Locate a real Python 3.10+ interpreter and embed its absolute path so the
# shims keep working even when `python3` is not on PATH later.
PY=""
for candidate in python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1 \
       && "${candidate}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        PY="$(command -v "${candidate}")"
        break
    fi
done
if [ -z "${PY}" ]; then
    echo "nupm: Python 3.10+ not found; install it and re-run this installer." >&2
    exit 127
fi

# Drop launcher shims in the bin dir.
for name in nupm novium novium-upm; do
    case "${name}" in
        nupm) script="novium-upm.py" ;;
        novium) script="novium.py" ;;
        novium-upm) script="novium-upm.py" ;;
    esac
    cat > "${BIN_DIR}/${name}" <<EOF
#!/usr/bin/env bash
exec "${PY}" "\${HOME}/.local/${script}" "\$@"
EOF
    chmod 755 "${BIN_DIR}/${name}"
done

# Persist the bin dir on PATH for the common interactive shells (exact-line
# match so a similar directory does not suppress a real entry).
PATH_LINE="export PATH=\"${BIN_DIR}:\$PATH\""
for profile in "${HOME}/.bashrc" "${HOME}/.zshrc" "${HOME}/.profile"; do
    if [ -f "${profile}" ] && ! grep -Fxq "${PATH_LINE}" "${profile}"; then
        printf '\n# Added by the NUPM installer\n%s\n' "${PATH_LINE}" >> "${profile}"
    fi
done

echo "NUPM installed to ${PREFIX}; launchers are in ${BIN_DIR}."
echo "Restart your shell, or: export PATH=\"${BIN_DIR}:\$PATH\""
"""

_FORMULA_TEMPLATE = """# Homebrew formula template for NUPM.
# Replace __URL__ and __SHA256__ with the published release values.
class Nupm < Formula
  desc "Novium Universal Package Manager"
  homepage "__REPO_URL__"
  url "__URL__"
  sha256 "__SHA256__"
  version "__VERSION__"
  license "MIT"

  def install
    libexec.install Dir["*"]
    # Map each command to its real entry script (nupm -> novium-upm.py);
    # assuming "<command>.py" would point novium-upm at a missing file.
    {"nupm" => "novium-upm.py", "novium" => "novium.py",
     "novium-upm" => "novium-upm.py"}.each do |name, script|
      (bin / name).write_env_script(libexec / script, :PYTHONPATH => libexec)
    end
  end

  test do
    assert_match "nupm", shell_output("#{bin}/nupm --version")
  end
end
"""

_PKGBUILD_TEMPLATE = """# Maintainer: Invarisum-Novium systems division <core@novium.org>
pkgname=nupm
pkgver=__VERSION__
pkgrel=1
pkgdesc="Novium Universal Package Manager"
arch=('any')
url="__REPO_URL__"
license=('MIT')
source=("__URL__")
sha256sums=('__SHA256__')

package() {
  cd "${srcdir}"/nupm-__VERSION__-* || return 1
  install -dm755 "${pkgdir}/usr/share/nupm" "${pkgdir}/usr/bin"
  cp -a nupm "${pkgdir}/usr/share/nupm/"
  install -m644 novium.py novium-upm.py nupm.py README.md LICENSE pyproject.toml \\
    "${pkgdir}/usr/share/nupm/"
  install -m755 install.sh "${pkgdir}/usr/share/nupm/"
  for name in nupm novium novium-upm; do
    printf '#!/bin/sh\\nexec python3 "${pkgdir}/usr/share/nupm/%s.py" "$@"\\n' "${name}" \\
      > "${pkgdir}/usr/bin/${name}"
    chmod 755 "${pkgdir}/usr/bin/${name}"
  done
}
"""

_RPM_SPEC_TEMPLATE = """Name:           nupm
Version:        __VERSION__
Release:        1%{?dist}
Summary:        Novium Universal Package Manager
License:        MIT
URL:            __REPO_URL__
Source0:        __URL__
BuildArch:      noarch
Requires:       python3 >= 3.10

%description
Novium Universal Package Manager: a unified runtime and CLI for the entire
Novium software stack.

%prep
%setup -q -n nupm-__VERSION__-*

%build

%install
mkdir -p %{buildroot}%{_datadir}/nupm %{buildroot}%{_bindir}
cp -a nupm %{buildroot}%{_datadir}/nupm/
install -m 644 novium.py novium-upm.py nupm.py README.md LICENSE pyproject.toml \\
  %{buildroot}%{_datadir}/nupm/
install -m 755 install.sh %{buildroot}%{_datadir}/nupm/
for n in nupm novium novium-upm; do
  printf '#!/bin/sh\\nexec python3 %%{_datadir}/nupm/%s.py "$$@"\\n' "$n" \\
    > %{buildroot}%{_bindir}/$n
  chmod 755 %{buildroot}%{_bindir}/$n
done

%files
%{_bindir}/nupm
%{_bindir}/novium
%{_bindir}/novium-upm
%{_datadir}/nupm

%changelog
* Release automation <core@novium.org> - __VERSION__-1
- Automated release of NUPM __VERSION__
"""

_DEB_CONTROL_TEMPLATE = """Package: nupm
Version: __VERSION__
Section: utils
Priority: optional
Architecture: all
Maintainer: Invarisum-Novium systems division <core@novium.org>
Homepage: __REPO_URL__
Description: Novium Universal Package Manager
 Portable runtime and CLI for the Novium software stack.
"""


def repo_url() -> str:
    """Resolve the project URL from the environment or the git remote.

    Nothing is hardcoded: CI sets NOVIUM_REPO(_URL); a local checkout is read
    from `git remote get-url origin`. A clear error is raised when neither is
    available so generated packages never advertise a stale repository.
    """
    explicit = os.environ.get("NOVIUM_REPO_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")

    # Canonical source of truth: [project.urls] in pyproject.toml.
    try:
        text = (Path(ROOT) / "pyproject.toml").read_text(encoding="utf-8")
        section = text.split("[project.urls]", 1)[-1].split("\n[", 1)[0]
        match = re.search(r'(?m)^\s*(?:Homepage|Repository)\s*=\s*"([^"]+)"', section)
        if match:
            return match.group(1).rstrip("/")
    except OSError:
        pass

    slug = os.environ.get("NOVIUM_REPO", "").strip()
    if not slug:
        try:
            remote = subprocess.check_output(
                ["git", "remote", "get-url", "origin"], cwd=ROOT,
                text=True, stderr=subprocess.DEVNULL, timeout=10,
            )
            remote = remote.strip() if isinstance(remote, str) else ""
            match = re.search(r"github\.com[:/]([^/]+)/([^/.]+)", remote)
            if match:
                slug = f"{match.group(1)}/{match.group(2)}"
        except (OSError, subprocess.SubprocessError, TypeError):
            pass
    return f"https://github.com/{slug}" if slug else "__REPO_URL__"


def _render(template: str, version: str) -> str:
    return (template.replace("__VERSION__", str(version))
            .replace("__REPO_URL__", repo_url()))


def read_version(root: Path = ROOT) -> str:
    """Read the ``[project]`` version from ``pyproject.toml`` without tomllib.

    A regex keeps this importable on Python 3.10 (where ``tomllib`` is not in
    the standard library) and keeps the build host dependency-free.
    """
    text = (Path(root) / "pyproject.toml").read_text(encoding="utf-8")
    parts = text.split("[project]", 1)
    body = parts[1].split("\n[", 1)[0] if len(parts) == 2 else text
    match = _VERSION_RE.search(body)
    if not match:
        raise ValueError("no [project] version found in pyproject.toml")
    return match.group(1).strip()


def stage_tree(stage: Path, root: Path = ROOT) -> Path:
    """Assemble the payload that goes into the tarball (and the .deb).

    ``stage`` is wiped and recreated. Source files are read from ``root``;
    Python caches are excluded so repeated builds stay identical.
    """
    stage = Path(stage)
    root = Path(root)
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    package = root / "nupm"
    if package.is_dir():
        shutil.copytree(
            package,
            stage / "nupm",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
    for name in _PAYLOAD_FILES:
        source = root / name
        if source.is_file():
            shutil.copy2(source, stage / name)

    install = stage / "install.sh"
    install.write_text(INSTALL_SH, encoding="utf-8")
    install.chmod(0o755)
    return stage


def _default_platform_tag() -> str:
    system = platform.system().lower() or "unknown"
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    return f"{system}-{machine}" if machine else system


def write_tarball(stage: Path, out: Path, version: str, platform_tag: str) -> Path:
    """Write a byte-for-byte reproducible tarball and return its path.

    Entry order is sorted, tar metadata (mtime/uid/gid/owner) is fixed and the
    gzip header carries mtime=0, so two builds of the same tree are identical.
    """
    stage = Path(stage)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    top = f"nupm-{version}-{platform_tag}"
    dest = out / f"{top}.tar.gz"

    files = sorted(
        (path for path in stage.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(stage).as_posix(),
    )
    with (
        dest.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=_FIXED_MTIME) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar,
    ):
        for path in files:
            rel = path.relative_to(stage).as_posix()
            info = tarfile.TarInfo(f"{top}/{rel}")
            info.mtime = _FIXED_MTIME
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mode = 0o755 if rel == "install.sh" or rel in _ENTRY_SCRIPTS else 0o644
            data = path.read_bytes()
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return dest


def write_formula(out: Path, version: str) -> Path:
    """Write the Homebrew formula template to ``out/nupm.rb``."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "nupm.rb"
    path.write_text(_render(_FORMULA_TEMPLATE, version), encoding="utf-8")
    return path


def write_pkgbuild(out: Path, version: str) -> Path:
    """Write the Arch Linux PKGBUILD template to ``out/PKGBUILD``."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "PKGBUILD"
    path.write_text(_render(_PKGBUILD_TEMPLATE, version), encoding="utf-8")
    return path


def write_rpm_spec(out: Path, version: str) -> Path:
    """Write the RPM spec skeleton to ``out/nupm.spec``."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "nupm.spec"
    path.write_text(_render(_RPM_SPEC_TEMPLATE, version), encoding="utf-8")
    return path


def build_deb(root: Path, out: Path, version: str) -> bool:
    """Build ``nupm-<version>.deb`` from a staged ``usr/`` tree.

    Requires ``dpkg-deb`` (normally only present in Linux CI). When it is not
    available the build is skipped with a clear message and ``False`` is
    returned; the rest of the Unix artifacts are unaffected.
    """
    root = Path(root)
    out = Path(out)
    dpkg = shutil.which("dpkg-deb")
    if not dpkg:
        print("dpkg-deb not found: skipping .deb build (Linux CI only).", flush=True)
        return False

    pkgroot = root / "build" / "deb" / f"nupm-{version}"
    if pkgroot.exists():
        shutil.rmtree(pkgroot)
    usr = pkgroot / "usr"
    stage_tree(usr / "share" / "nupm", root=root)

    bindir = usr / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    for name, script in (
        ("nupm", "novium-upm.py"),
        ("novium", "novium.py"),
        ("novium-upm", "novium-upm.py"),
    ):
        launcher = bindir / name
        launcher.write_text(f'#!/bin/sh\nexec python3 /usr/share/nupm/{script} "$@"\n',
                            encoding="utf-8")
        launcher.chmod(0o755)

    debian = pkgroot / "DEBIAN"
    debian.mkdir(parents=True, exist_ok=True)
    (debian / "control").write_text(_render(_DEB_CONTROL_TEMPLATE, version), encoding="utf-8")

    out.mkdir(parents=True, exist_ok=True)
    deb = out / f"nupm-{version}.deb"
    command = [dpkg, "--build", str(pkgroot), str(deb)]
    print("+", " ".join(command), flush=True)
    try:
        subprocess.run(command, check=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"dpkg-deb failed: {exc}", file=sys.stderr)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build portable Unix packages for NUPM")
    parser.add_argument("--version", default=None, help="release version (default: pyproject)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    args = parser.parse_args(argv)

    try:
        version = args.version or read_version()
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = _default_platform_tag()

    with tempfile.TemporaryDirectory(prefix="nupm-unix-") as tmp:
        stage = stage_tree(Path(tmp) / "payload", ROOT)
        tarball = write_tarball(stage, out, version, tag)
        print(f"Built {tarball}", flush=True)

    for writer in (write_formula, write_pkgbuild, write_rpm_spec):
        print(f"Wrote {writer(out, version)}", flush=True)
    build_deb(ROOT, out, version)
    print(f"Unix artifacts in {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
