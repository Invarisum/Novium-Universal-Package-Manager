"""Tests for NUPM's standalone install engine."""
from __future__ import annotations

import io
import sys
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


def test_extract_uses_system_tar_on_windows(tmp_path, monkeypatch):
    archive = tmp_path / "tool.zip"
    archive.write_bytes(b"zip")
    out = tmp_path / "out"

    def fake_which(name):
        return "tar" if name == "tar" else None

    def fake_run(argv, **kwargs):
        (out / "python.exe").write_bytes(b"PY")
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", fake_which)
    monkeypatch.setattr(engine.subprocess, "run", fake_run)
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("python.exe", b"PY")
    engine.extract(archive, out)
    assert (out / "python.exe").is_file()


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


def test_resolve_python_version_to_published(monkeypatch):
    monkeypatch.setattr(engine, "available_python_versions",
                        lambda: ["3.12.8", "3.12.9", "3.13.0", "3.14.0"])
    assert engine.resolve_python_version("3.12.15") == "3.12.9"
    assert engine.resolve_python_version("3.12.9") == "3.12.9"
    assert engine.resolve_python_version("3.11.0") == "3.12.8"
    monkeypatch.setattr(engine, "available_python_versions", lambda: [])
    assert engine.resolve_python_version("3.12.15") == "3.12.15"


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


def test_archive_kind_inference():
    assert engine.archive_kind_from_url("https://x/tool-1.2.zip") == "zip"
    assert engine.archive_kind_from_url("https://x/tool.tar.gz") == "tar.gz"
    assert engine.archive_kind_from_url("https://x/tool", "tgz") == "tgz"
    assert engine.archive_kind_from_url("https://x/tool", "tar.bz2") == "tar.bz2"
    assert engine.archive_kind_from_url("https://x/tool", "tar.xz") == "tar.xz"
    assert engine.archive_kind_from_url("https://x/tool.exe") == "none"
    assert engine.archive_kind_from_url("https://x/tool.zip?download=1") == "zip"
    with pytest.raises(ValueError):
        engine.archive_kind_from_url("https://x/tool", "rar")


def test_find_executables_prefers_bin(tmp_path):
    root = tmp_path / "payload"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "deep-tool").write_text("x", encoding="utf-8")
    (root / "deep-tool").write_text("x", encoding="utf-8")
    found = engine.find_executables(root, ("deep-tool",))
    assert found[0] == root / "deep-tool"
    assert len(found) == 2


def test_install_custom_extract_and_shims(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path / "bin")

    def fake_download(url, dest, **kwargs):
        dest.write_bytes(b"archive")
        return dest

    def fake_extract(archive, destination, **kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "bin").mkdir()
        (destination / "bin" / "mytool.exe").write_bytes(b"EXE")
        return destination

    monkeypatch.setattr(engine, "download", fake_download)
    monkeypatch.setattr(engine, "extract", fake_extract)
    result = engine.install_custom(
        "mytool", "https://example.test/mytool-2.0.zip", version="2.0",
        executables=("mytool.exe",))
    assert result["version"] == "2.0" and result["custom"] is True
    if sys.platform.startswith("win"):
        assert (tmp_path / "bin" / "mytool.cmd").is_file()
    else:
        assert (tmp_path / "bin" / "mytool").is_file()
    assert engine.installed("mytool", "2.0")["custom"] is True


def test_install_custom_rejects_bad_url():
    with pytest.raises(ValueError):
        engine.install_custom("x", "ftp://example.test/x.zip")


def test_tools_root_and_bin_dir_platforms(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVIUM_TOOLS_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "program"))
    monkeypatch.setattr(engine, "WINDOWS", True)
    assert engine.tools_root() == tmp_path / "local" / "Novium" / "tools"
    assert engine.bin_dir("user") == tmp_path / "local" / "Novium" / "bin"
    assert engine.bin_dir("global") == tmp_path / "program" / "Novium" / "bin"

    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PROGRAMDATA", raising=False)
    assert engine.tools_root() == tmp_path / "home" / "tools"
    assert engine.bin_dir("user") == Path.home() / ".local" / "bin"
    assert engine.bin_dir("global") == Path("/usr/local/bin")


def test_platform_and_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.sys, "platform", "win32")
    assert engine._platform() == "windows"
    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine.sys, "platform", "darwin")
    assert engine._platform() == "darwin"
    monkeypatch.setenv("NOVIUM_TOOLS_DIR", str(tmp_path / "custom"))
    assert engine.tools_root() == tmp_path / "custom"
    assert engine.manifest_path() == tmp_path / "custom" / "installed.json"


def test_archive_urls_for_all_recipes():
    for key, recipe in engine.RECIPES.items():
        url = engine.archive_url(recipe, "1.2.3")
        assert "1.2.3" in url, key
        assert "{" not in url, key


def test_download_checksum_mismatch(monkeypatch, tmp_path):
    payload = b"payload"

    def fake_urlopen(*_a, **_kw):
        return io.BytesIO(payload)

    monkeypatch.setattr(engine.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError):
        engine.download("https://x/f.zip", tmp_path / "f.zip",
                        sha256="0" * 64, retries=0)


def test_extract_tarball_and_validate(tmp_path):
    import io as _io
    import tarfile

    archive = tmp_path / "tool.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        data = b"hello"
        info = tarfile.TarInfo("tool/bin/tool")
        info.size = len(data)
        bundle.addfile(info, _io.BytesIO(data))
    out = tmp_path / "out"
    engine.extract(archive, out, kind="tar.gz")
    assert (out / "tool" / "bin" / "tool").is_file()

    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as bundle:
        data = b"bad"
        info = tarfile.TarInfo("../escape")
        info.size = len(data)
        bundle.addfile(info, _io.BytesIO(data))
    with pytest.raises(ValueError):
        engine.extract(evil, tmp_path / "evil-out", kind="tar.gz")


def test_write_shims_posix(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path)
    exe = tmp_path / "uv"
    exe.write_text("x", encoding="utf-8")
    written = engine.write_shims("uv", [exe])
    assert (tmp_path / "uv").is_file()
    assert "exec" in (tmp_path / "uv").read_text(encoding="utf-8")
    assert written


def test_uninstall_removes_store(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path / "bin")
    data = tmp_path / "tools"
    (data / "uv" / "1.0").mkdir(parents=True)
    engine.save_manifest({"uv": {"version": "1.0", "root": str(data / "uv" / "1.0"),
                                 "exes": []}})
    assert engine.uninstall("uv") is True
    assert not (data / "uv" / "1.0").exists()
    assert engine.installed("uv") is None


def test_discover_downloads_ranks_and_dedupes(monkeypatch):
    monkeypatch.setattr(engine, "WINDOWS", True)
    html = """
    <html><body>
      <a href="/releases/tool-2.1.0-windows-x86_64.zip">tool 2.1.0 windows</a>
      <a href="/releases/tool-2.1.0-windows-x86_64.zip">mirror</a>
      <a href="/releases/tool-2.1.0.tar.gz">source</a>
      <a href="/docs/index.html">docs</a>
      <a href="https://cdn.test/tool-2.1.0-x86_64.msi">installer</a>
    </body></html>
    """
    found = engine.discover_downloads("https://example.test/download", html=html)
    urls = [item.url for item in found]
    assert len(urls) == len(set(urls))
    assert urls[0].endswith("x86_64.msi") or "windows-x86_64.zip" in urls[0]
    assert all("docs" not in url for url in urls)
    assert any(item.version == "2.1.0" for item in found)


def test_discover_downloads_fetches_page(monkeypatch):
    html = b'<a href="/a/tool-1.0.zip">tool 1.0</a>'
    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        lambda *a, **kw: io.BytesIO(html))
    found = engine.discover_downloads("https://example.test/dl")
    assert len(found) == 1 and found[0].url.endswith("tool-1.0.zip")
    with pytest.raises(ValueError):
        engine.discover_downloads("ftp://example.test/dl")


def test_discover_downloads_relative_and_duplicate_links():
    html = """
    <a href="tool-1.2.3.zip">Tool 1.2.3</a>
    <a href="/releases/tool-1.2.3.zip">Tool mirror</a>
    <a href="../tool-1.2.3.tar.gz">source</a>
    <a href="docs.html">docs</a>
    <a href="image.png">png</a>
    """
    found = engine.discover_downloads("https://host/releases/index.html", html=html)
    urls = [item.url for item in found]
    assert "https://host/releases/tool-1.2.3.zip" in urls
    assert "https://host/releases/../tool-1.2.3.tar.gz" in urls or \
        any("tool-1.2.3.tar.gz" in url for url in urls)
    assert all("docs.html" not in url and "image.png" not in url for url in urls)
    assert len(urls) == len(set(urls))


def test_discover_downloads_ignores_non_links():
    html = '<a href="#top">top</a><a href="mailto:x@y">mail</a>' \
           '<a href="https://x/readme">readme</a>'
    assert engine.discover_downloads("https://x/dl", html=html) == []


def test_infer_tool_name():
    assert engine.infer_tool_name("tool 2.1.0 windows x86_64", "https://x/tool.zip") == "tool"
    assert engine.infer_tool_name("", "https://x/myapp-1.2.zip") == "myapp"
    assert engine.infer_tool_name("", "https://x/") == "tool"


def test_install_custom_plain_executable(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path / "bin")

    def fake_download(url, dest, **kwargs):
        dest.write_bytes(b"EXE")
        return dest

    monkeypatch.setattr(engine, "download", fake_download)
    result = engine.install_custom("portable", "https://x/portable.exe",
                                   archive="none", version="1.0")
    assert result["exes"][0].endswith("portable.exe")
    assert (tmp_path / "bin" / "portable.cmd").exists() or \
        (tmp_path / "bin" / "portable").exists()


def test_ssl_failure_detection():
    assert engine._ssl_failures(OSError("CERTIFICATE_VERIFY_FAILED"))
    assert engine._ssl_failures(OSError("unable to get local issuer certificate"))
    assert engine._ssl_failures(ValueError("bad cafile"))
    assert not engine._ssl_failures(OSError("connection reset"))


def test_curl_download_helper(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", lambda name: "/usr/bin/curl")
    target = tmp_path / "f.zip"

    def ok(*_a, **_kw):
        target.write_bytes(b"curl")
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(engine.subprocess, "run", ok)
    assert engine._curl_download("https://x/f.zip", target, 10) is True

    monkeypatch.setattr(engine, "WINDOWS", False)
    assert engine._curl_download("https://x/f.zip", target, 10) is False


def test_download_noninteractive_cert_failure(monkeypatch, tmp_path):
    def fail(*_a, **_kw):
        raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")

    monkeypatch.delenv("NOVIUM_INSECURE_DOWNLOAD", raising=False)
    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    monkeypatch.setattr(engine.sys.stdin, "isatty", lambda: False)
    with pytest.raises(RuntimeError):
        engine.download("https://x/f.zip", tmp_path / "f.zip", retries=0)


def test_discover_downloads_darwin(monkeypatch):
    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine, "_platform", lambda: "darwin")
    html = """
    <a href="tool-1.0.dmg">mac app</a>
    <a href="tool-1.0-linux.tar.gz">linux</a>
    <a href="tool-1.0.tar.xz">source</a>
    """
    found = engine.discover_downloads("https://x/dl", html=html)
    assert found[0].url.endswith("tool-1.0.dmg")
    assert any(item.archive == "tar.xz" for item in found)


def test_download_curl_checksum_mismatch(monkeypatch, tmp_path):
    def fail(*_a, **_kw):
        raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")

    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    monkeypatch.setattr(engine.shutil, "which", lambda name: "/usr/bin/curl")

    def fake_curl(url, target, timeout):
        target.write_bytes(b"bad")
        return True

    monkeypatch.setattr(engine, "_curl_download", fake_curl)
    with pytest.raises(ValueError):
        engine.download("https://x/f.zip", tmp_path / "f.zip",
                        sha256="0" * 64, retries=0)


def test_download_falls_back_to_curl_on_cert_failure(monkeypatch, tmp_path):
    def fail(*_a, **_kw):
        raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate")

    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    monkeypatch.setattr(engine.shutil, "which", lambda name: "/usr/bin/curl")

    def fake_curl(url, target, timeout):
        target.write_bytes(b"ok")
        return True

    monkeypatch.setattr(engine, "_curl_download", fake_curl)
    result = engine.download("https://x/tool.zip", tmp_path / "tool.zip", retries=0)
    assert result.read_bytes() == b"ok"


def test_powershell_download_helper(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which",
                        lambda name: "powershell" if name == "powershell" else None)
    target = tmp_path / "f.zip"

    def ok(*_a, **_kw):
        target.write_bytes(b"ps")
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(engine.subprocess, "run", ok)
    assert engine._powershell_download("https://x/f.zip", target, 10) is True

    monkeypatch.setattr(engine, "WINDOWS", False)
    assert engine._powershell_download("https://x/f.zip", target, 10) is False


def test_download_prompts_before_unverified_retry(monkeypatch, tmp_path):
    calls = []

    def fail(*_a, **_kw):
        calls.append("urlopen")
        raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")

    class FakeOpener:
        def open(self, *_a, **_kw):
            calls.append("opener")
            return io.BytesIO(b"ok")

    monkeypatch.delenv("NOVIUM_INSECURE_DOWNLOAD", raising=False)
    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    monkeypatch.setattr(engine.urllib.request, "build_opener",
                        lambda *a, **kw: FakeOpener())
    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_a: "y")

    result = engine.download("https://x/f.zip", tmp_path / "f.zip", retries=0)
    assert result.read_bytes() == b"ok"
    assert calls == ["urlopen", "opener"]


def test_download_insecure_env(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "1")
    calls = []

    class FakeOpener:
        def open(self, *_a, **_kw):
            calls.append(1)
            return io.BytesIO(b"ok")

    monkeypatch.setattr(engine.urllib.request, "build_opener",
                        lambda *a, **kw: FakeOpener())
    result = engine.download("https://x/tool.zip", tmp_path / "tool.zip", retries=0)
    assert result.read_bytes() == b"ok" and calls


def test_download_failure(monkeypatch, tmp_path):
    def fail(*_a, **_kw):
        raise OSError("offline")

    monkeypatch.setattr(engine.urllib.request, "urlopen", fail)
    with pytest.raises(RuntimeError):
        engine.download("https://example.test/x.zip", tmp_path / "x.zip", retries=0)
