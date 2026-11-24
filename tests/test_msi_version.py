"""WiX product versions must be numeric even for PEP 440 prereleases."""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts import build_windows_msi as msi


def test_wix_version_normalizes_prerelease():
    assert msi.wix_version("1.4.0rc2") == "1.4.0.0"
    assert msi.wix_version("1.4.0.dev1") == "1.4.0.0"
    assert msi.wix_version("2.0") == "2.0.0.0"


def test_wix_version_rejects_garbage():
    with pytest.raises(ValueError):
        msi.wix_version("not-a-version")


def test_write_wxs_uses_numeric_version(tmp_path):
    exe_dir = tmp_path / "exes"
    exe_dir.mkdir()
    (exe_dir / "nupm.exe").write_bytes(b"MZ")
    (exe_dir / "novium.exe").write_bytes(b"MZ")
    path = msi.write_wxs("1.4.0rc2", exe_dir)
    text = Path(path).read_text(encoding="utf-8")
    assert 'Version="1.4.0.0"' in text
    assert 'Version="1.4.0rc2"' not in text
