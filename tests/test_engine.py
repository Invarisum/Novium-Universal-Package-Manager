"""Tests for NUPM's standalone install engine."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from nupm import engine


def test_archive_url_uses_recipe_placeholders():
    url = engine.archive_url(engine.RECIPES["python"], "3.12.9")
    assert "3.12.9" in url and "python.org" in url
    assert "{version}" not in url


def test_unknown_recipe():
    with pytest.raises(ValueError):
        engine.install("not-a-tool")


def test_extract_rejects_traversal(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../outside.txt", "bad")
    with pytest.raises(ValueError):
        engine.extract(archive, tmp_path / "out")


def test_extract_and_find_executables(tmp_path):
    archive = tmp_path / "tool.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("tool-v1/uv.exe", "binary")
        bundle.writestr("tool-v1/README", "doc")
    out = tmp_path / "out"
    engine.extract(archive, out)
    found = engine.find_executables(out, ("uv.exe", "uv"))
    assert found == [out / "tool-v1" / "uv.exe"]


def test_manifest_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path)
    assert engine.load_manifest() == {}
    engine.save_manifest({"python": {"version": "3.12.9"}})
    assert engine.installed("python", "3.12.9")["version"] == "3.12.9"
    assert engine.installed("python", "3.11.0") is None


def test_write_shims_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path)
    exe = tmp_path / "python.exe"
    exe.write_bytes(b"PY")
    written = engine.write_shims("python", [exe])
    names = {path.name for path in written}
    assert {"python.cmd", "python.ps1", "python3.cmd"} <= names
    assert str(exe) in (tmp_path / "python.cmd").read_text(encoding="utf-8")


def test_install_uses_engine_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path / "bin")
    payload = tmp_path / "payload"
    payload.mkdir()
    (payload / "uv.exe").write_bytes(b"UV")

    def fake_download(url, dest, **kwargs):
        dest.write_bytes(b"archive")
        return dest

    def fake_extract(archive, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "uv.exe").write_bytes(b"UV")
        return destination

    monkeypatch.setattr(engine, "download", fake_download)
    monkeypatch.setattr(engine, "extract", fake_extract)
    result = engine.install("uv", "0.5.0")
    assert result["version"] == "0.5.0"
    assert result["cached"] is False
    assert Path(result["exes"][0]).is_file()
    assert engine.installed("uv", "0.5.0") is not None

    cached = engine.install("uv", "0.5.0")
    assert cached["cached"] is True
    assert engine.uninstall("uv") is True
    assert engine.installed("uv") is None


def test_download_failure(monkeypatch, tmp_path):
    def fail(*_a, **_kw):
        raise OSError("offline")

    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    with pytest.raises(RuntimeError):
        engine.download("https://example.test/x.zip", tmp_path / "x.zip", retries=0)
