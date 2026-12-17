"""Native package-manager channels: Homebrew formula and Chocolatey package.

The release build must produce artifacts that ``brew install`` and
``choco install`` can consume without manual edits: the formula carries the
real release URL + SHA-256, and the Chocolatey ``chocolateyInstall.ps1``
verifies the released setup EXE.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

import scripts.build_chocolatey_package as choco
import scripts.build_linux_packages as blp


def test_formula_without_tarball_keeps_placeholders(tmp_path: Path) -> None:
    path = blp.write_formula(tmp_path, "1.2.3")
    text = path.read_text(encoding="utf-8")
    assert "__URL__" in text and "__SHA256__" in text


def test_formula_with_tarball_is_install_ready(tmp_path: Path,
                                               monkeypatch) -> None:
    monkeypatch.setenv("NOVIUM_REPO_URL", "https://github.com/acme/nupm")
    tarball = tmp_path / "nupm-1.2.3-linux-x86_64.tar.gz"
    tarball.write_bytes(b"release-payload")
    path = blp.write_formula(tmp_path / "out", "1.2.3", tarball=tarball)
    text = path.read_text(encoding="utf-8")
    assert '__SHA256__' not in text
    assert "__URL__" not in text
    digest = hashlib.sha256(b"release-payload").hexdigest()
    assert f'sha256 "{digest}"' in text
    assert ("url \"https://github.com/acme/nupm/releases/download/v1.2.3/"
            "nupm-1.2.3-linux-x86_64.tar.gz\"") in text


def test_nuspec_version_prerelease_gets_hyphen() -> None:
    assert choco.nuspec_version("1.4.0") == "1.4.0"
    assert choco.nuspec_version("1.4.0b3") == "1.4.0-b3"
    assert choco.nuspec_version("2.0.0rc1") == "2.0.0-rc1"
    assert choco.nuspec_version("3.1.4dev5") == "3.1.4-dev5"


def test_build_writes_install_scripts_without_choco(tmp_path: Path,
                                                   monkeypatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    repo = "https://github.com/acme/nupm"
    url = f"{repo}/releases/download/v1.4.0/nupm-setup.exe"
    sha = "a" * 64
    result = choco.build(tmp_path, "1.4.0b3", repo, url, sha)
    # Without choco the nuspec is returned and the tree is complete.
    pkg_dir = tmp_path / "nupm"
    assert (pkg_dir / "nupm.nuspec").read_text(encoding="utf-8").find(
        "<version>1.4.0-b3</version>") > 0
    install = (pkg_dir / "tools" / "chocolateyInstall.ps1").read_bytes()
    assert url.encode() in install
    assert sha.encode() in install
    assert b"'--quiet'" in install
    uninstall = (pkg_dir / "tools" / "chocolateyUninstall.ps1").read_bytes()
    assert b"--uninstall --quiet" in uninstall
    assert result == pkg_dir / "nupm.nuspec"


def test_build_replaces_stale_tree(tmp_path: Path,
                                   monkeypatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    pkg_dir = tmp_path / "nupm"
    (pkg_dir / "tools").mkdir(parents=True)
    stale = pkg_dir / "tools" / "stale.txt"
    stale.write_text("old", encoding="utf-8")
    choco.build(tmp_path, "1.0.0", "https://github.com/a/b", "u", "c" * 64)
    assert not stale.exists()


def test_main_computes_sha256_from_setup_exe(tmp_path: Path,
                                             monkeypatch) -> None:
    monkeypatch.setenv("NOVIUM_REPO_URL", "https://github.com/acme/nupm")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    setup = tmp_path / "nupm-setup.exe"
    setup.write_bytes(b"MZ-fake-setup")
    out = tmp_path / "choco"
    rc = choco.main(["--out", str(out), "--setup-exe", str(setup)])
    assert rc == 0
    install = (out / "nupm" / "tools" / "chocolateyInstall.ps1").read_bytes()
    expected = hashlib.sha256(b"MZ-fake-setup").hexdigest().encode()
    assert expected in install
    assert b"releases/download/v" in install


def test_main_requires_existing_setup_exe(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        choco.main(["--out", str(tmp_path), "--setup-exe",
                    str(tmp_path / "missing.exe")])


def test_main_warns_without_hash(tmp_path: Path, monkeypatch,
                                 capsys) -> None:
    monkeypatch.setenv("NOVIUM_REPO_URL", "https://github.com/acme/nupm")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    rc = choco.main(["--out", str(tmp_path)])
    assert rc == 0
    err = capsys.readouterr().err
    assert "no --setup-sha256" in err
