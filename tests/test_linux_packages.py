"""Hermetic tests for the portable Unix (Linux/macOS) package builders."""
from __future__ import annotations

import tarfile
from pathlib import Path
from unittest import mock

import pytest

from scripts import build_linux_packages as blp


def _fake_repo(root: Path) -> Path:
    """Create a minimal checkout-like tree used by the staging tests."""
    (root / "nupm").mkdir(parents=True)
    (root / "nupm" / "__init__.py").write_text("__version__ = '9.9.9'\n", encoding="utf-8")
    (root / "nupm" / "cli.py").write_text("def main():\n    return 0\n", encoding="utf-8")
    for name in ("novium.py", "novium-upm.py", "nupm.py"):
        (root / name).write_text("print('entry')\n", encoding="utf-8")
    (root / "README.md").write_text("# NUPM\n", encoding="utf-8")
    (root / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nversion = "3.2.1"\n', encoding="utf-8")
    return root


def test_read_version(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "novium-upm"\nversion = "2.5.7"\n\n[tool.other]\nversion = "0.0.0"\n',
        encoding="utf-8",
    )
    assert blp.read_version(tmp_path) == "2.5.7"


def test_read_version_missing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "novium-upm"\n',
                                              encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        blp.read_version(tmp_path)


def test_stage_tree_contents(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path / "repo")
    cache = root / "nupm" / "__pycache__"
    cache.mkdir()
    (cache / "cli.pyc").write_bytes(b"junk")

    stage = blp.stage_tree(tmp_path / "stage", root)

    assert (stage / "nupm" / "cli.py").is_file()
    assert (stage / "nupm" / "__init__.py").is_file()
    assert not (stage / "nupm" / "__pycache__").exists()
    for name in (
        "novium.py",
        "novium-upm.py",
        "nupm.py",
        "README.md",
        "LICENSE",
        "pyproject.toml",
        "install.sh",
    ):
        assert (stage / name).is_file(), name


def test_repo_url_is_read_from_project_metadata() -> None:
    assert blp.repo_url() == (
        "https://github.com/Invarisum/Novium-Universal-Package-Manager"
    )


def test_repo_url_env_override(monkeypatch) -> None:
    monkeypatch.setenv("NOVIUM_REPO_URL", "https://example.test/fork/")
    assert blp.repo_url() == "https://example.test/fork"


def test_repo_url_placeholder_when_undiscoverable(tmp_path: Path, monkeypatch) -> None:
    root = _fake_repo(tmp_path / "repo")
    monkeypatch.setattr(blp, "ROOT", root)
    monkeypatch.delenv("NOVIUM_REPO_URL", raising=False)
    monkeypatch.delenv("NOVIUM_REPO", raising=False)
    with mock.patch.object(blp.subprocess, "check_output", return_value=None):
        assert blp.repo_url() == "__REPO_URL__"


def test_installer_script_content(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path / "repo")
    stage = blp.stage_tree(tmp_path / "stage", root)
    text = (stage / "install.sh").read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash")
    for needle in ("$HOME/.local", "PATH", "bin", "nupm", "python3"):
        assert needle in text, needle


def test_write_tarball_deterministic(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path / "repo")
    stage = blp.stage_tree(tmp_path / "stage", root)
    first = blp.write_tarball(stage, tmp_path / "out1", "1.2.3", "linux-x86_64")
    second = blp.write_tarball(stage, tmp_path / "out2", "1.2.3", "linux-x86_64")

    assert first.name == second.name == "nupm-1.2.3-linux-x86_64.tar.gz"
    assert first.read_bytes() == second.read_bytes()

    with tarfile.open(first, "r:gz") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        assert names == sorted(names)
        assert all(member.mtime == 0 for member in members)
        assert "nupm-1.2.3-linux-x86_64/install.sh" in names
        assert "nupm-1.2.3-linux-x86_64/nupm/cli.py" in names
        assert "nupm-1.2.3-linux-x86_64/pyproject.toml" in names


def test_write_formula(tmp_path: Path) -> None:
    path = blp.write_formula(tmp_path / "out", "4.5.6")
    assert path.name == "nupm.rb"
    text = path.read_text(encoding="utf-8")
    assert "class Nupm < Formula" in text
    assert "4.5.6" in text
    assert "__URL__" in text
    assert "__SHA256__" in text
    assert "def install" in text


def test_write_formula_with_tarball_fills_url_and_sha256(
        tmp_path: Path, monkeypatch) -> None:
    tarball = tmp_path / "nupm-4.5.6-linux-x86_64.tar.gz"
    tarball.write_bytes(b"payload-bytes")
    monkeypatch.setenv("NOVIUM_REPO_URL", "https://github.com/acme/nupm")
    path = blp.write_formula(tmp_path / "out", "4.5.6", tarball=tarball)
    text = path.read_text(encoding="utf-8")
    assert "__URL__" not in text
    assert "__SHA256__" not in text
    assert ("url \"https://github.com/acme/nupm/releases/download/v4.5.6/"
            "nupm-4.5.6-linux-x86_64.tar.gz\"") in text
    import hashlib

    expected = hashlib.sha256(b"payload-bytes").hexdigest()
    assert f'sha256 "{expected}"' in text
    assert 'license "Apache-2.0"' in text


def test_write_pkgbuild(tmp_path: Path) -> None:
    path = blp.write_pkgbuild(tmp_path / "out", "4.5.6")
    assert path.name == "PKGBUILD"
    text = path.read_text(encoding="utf-8")
    assert "pkgname=nupm" in text
    assert "pkgver=4.5.6" in text
    assert "__URL__" in text
    assert "__SHA256__" in text
    assert "package()" in text


def test_write_rpm_spec(tmp_path: Path) -> None:
    path = blp.write_rpm_spec(tmp_path / "out", "4.5.6")
    assert path.name == "nupm.spec"
    text = path.read_text(encoding="utf-8")
    assert "Name:           nupm" in text
    assert "Version:        4.5.6" in text
    assert "Source0:        __URL__" in text
    assert "%install" in text
    assert "%files" in text


def test_build_deb_success(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path / "repo")
    out = tmp_path / "out"
    with mock.patch.object(blp.shutil, "which", return_value="/usr/bin/dpkg-deb"), \
         mock.patch.object(blp.subprocess, "run",
                           return_value=mock.Mock(returncode=0)) as run:
        assert blp.build_deb(root, out, "1.0.0") is True

    command = run.call_args.args[0]
    assert command[0] == "/usr/bin/dpkg-deb"
    assert "--build" in command
    assert command[-1] == str(out / "nupm-1.0.0.deb")
    control = (root / "build" / "deb" / "nupm-1.0.0" / "DEBIAN" / "control").read_text(
        encoding="utf-8"
    )
    assert "Package: nupm" in control
    assert "Version: 1.0.0" in control


def test_build_deb_skips_when_tool_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with mock.patch.object(blp.shutil, "which", return_value=None), \
         mock.patch.object(blp.subprocess, "run") as run:
        assert blp.build_deb(tmp_path / "repo", tmp_path / "out", "1.0.0") is False
    run.assert_not_called()
    assert "dpkg-deb" in capsys.readouterr().out


def test_main_creates_all_artifacts(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path / "repo")
    out = tmp_path / "dist"
    with mock.patch.object(blp, "ROOT", root), \
         mock.patch.object(blp, "build_deb", return_value=False):
        assert blp.main(["--version", "7.8.9", "--out", str(out)]) == 0

    assert list(out.glob("nupm-7.8.9-*.tar.gz"))
    assert (out / "nupm.rb").is_file()
    assert (out / "PKGBUILD").is_file()
    assert (out / "nupm.spec").is_file()
