"""The hosted static registry must be the zero-config default.

`nupm search` / `nupm install` previously fell back to an empty local
registry, so `nupm search chrome` found nothing. The default now resolves to
the hosted Pages registry (env/flag still override).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from nupm import registry as registry_mod
from nupm.cli import build_parser
from nupm.registry import DEFAULT_REGISTRY_URL, PackageRegistry


@pytest.fixture(autouse=True)
def _clean_registry_env(monkeypatch):
    monkeypatch.delenv("NOVIUM_REGISTRY", raising=False)


def _run(argv):
    args = build_parser().parse_args(argv)
    from nupm import commands

    commands._ensure_handler_globals(args.func)
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = args.func(args)
    return rc, buf.getvalue()


def test_default_registry_url_is_hosted_pages():
    assert DEFAULT_REGISTRY_URL.startswith(
        "https://invarisum.github.io/Novium-Universal-Package-Manager/")
    assert DEFAULT_REGISTRY_URL.endswith("registry.json")


def test_package_registry_defaults_to_hosted(monkeypatch):
    reg = PackageRegistry()
    assert reg.url == DEFAULT_REGISTRY_URL


def test_env_overrides_default(monkeypatch):
    monkeypatch.setenv("NOVIUM_REGISTRY", "https://example.test/reg.json")
    assert PackageRegistry().url == "https://example.test/reg.json"
    # An explicit URL still wins over the environment.
    assert PackageRegistry("https://other.test/r.json").url == \
        "https://other.test/r.json"


def test_explicit_local_dir_wins(tmp_path):
    assert PackageRegistry(str(tmp_path)).url == str(tmp_path)


def _make_registry(tmp_path: Path, entries: dict) -> str:
    index = {"name": "test", "registry_version": "1.0", "packages": entries}
    (tmp_path / "registry.json").write_text(json.dumps(index),
                                            encoding="utf-8")
    return str(tmp_path)


def test_search_finds_chrome_without_flags(tmp_path, monkeypatch):
    """Reproduction of the reported `nupm search chrome` -> no matches bug."""
    url = _make_registry(tmp_path, {
        "Google.Chrome": {"141.0": {
            "name": "Google.Chrome", "kind": "winget", "version": "141.0",
            "description": "Google Chrome browser",
            "url": "https://dl.example/chrome.exe", "sha256": "a" * 64,
            "options": {},
        }},
        "BlenderFoundation.Blender": {"4.1": {
            "name": "BlenderFoundation.Blender", "kind": "winget",
            "version": "4.1", "description": "Blender 3D suite",
            "url": "https://dl.example/blender.msi", "sha256": "b" * 64,
            "options": {},
        }},
    })
    monkeypatch.setattr(registry_mod, "DEFAULT_REGISTRY_URL", url)

    rc, out = _run(["search", "chrome"])
    assert rc == 0
    assert "Google.Chrome" in out
    assert "1 package(s) found" in out


def test_search_without_query_lists_every_package(tmp_path, monkeypatch):
    url = _make_registry(tmp_path, {
        "Google.Chrome": {"141.0": {
            "name": "Google.Chrome", "kind": "winget", "version": "141.0",
            "url": "https://dl.example/chrome.exe", "sha256": "a" * 64,
            "options": {}}},
        "Git.Git": {"2.47": {
            "name": "Git.Git", "kind": "winget", "version": "2.47",
            "url": "https://dl.example/git.exe", "sha256": "c" * 64,
            "options": {}}},
        "BlenderFoundation.Blender": {"4.1": {
            "name": "BlenderFoundation.Blender", "kind": "winget",
            "version": "4.1", "url": "https://dl.example/blender.msi",
            "sha256": "b" * 64, "options": {}}},
    })
    monkeypatch.setattr(registry_mod, "DEFAULT_REGISTRY_URL", url)

    rc, out = _run(["search"])
    assert rc == 0
    for name in ("Google.Chrome", "Git.Git", "BlenderFoundation.Blender"):
        assert name in out
    assert "3 package(s) found" in out

    rc, out = _run(["search", "--json"])
    payload = json.loads(out)
    assert payload["query"] == ""
    assert {r["name"] for r in payload["results"]} == {
        "Google.Chrome", "Git.Git", "BlenderFoundation.Blender"}


def test_search_reports_no_matches_with_hint(tmp_path, monkeypatch):
    url = _make_registry(tmp_path, {
        "Git.Git": {"2.47": {"name": "Git.Git", "kind": "winget",
                             "version": "2.47",
                             "url": "https://dl.example/git.exe",
                             "sha256": "c" * 64, "options": {}}},
    })
    monkeypatch.setattr(registry_mod, "DEFAULT_REGISTRY_URL", url)
    rc, out = _run(["search", "zzz-not-a-package"])
    assert rc == 0
    assert "No packages matched 'zzz-not-a-package'" in out


# ------------------------------------------------- friendly-name install -- #

def test_resolver_matches_publisher_package_basename():
    """`nupm install blender` resolves BlenderFoundation.Blender."""
    from nupm.resolver import DependencyResolver

    available = {
        "BlenderFoundation.Blender": {"5.3.1": {
            "name": "BlenderFoundation.Blender", "kind": "winget",
            "version": "5.3.1", "checksum": "a", "source": "winget"}},
        "Git.Git": {"2.47": {"name": "Git.Git", "kind": "winget",
                             "version": "2.47", "checksum": "c",
                             "source": "winget"}},
    }
    lookup = DependencyResolver()._lookup(available)
    assert lookup("blender", "lang") == available["BlenderFoundation.Blender"]
    # Exact id still wins.
    assert lookup("Git.Git", "lang") == available["Git.Git"]
    # Case-insensitive.
    assert lookup("BLENDER", "lang") == available["BlenderFoundation.Blender"]


def test_resolver_no_basename_match_when_ambiguous():
    from nupm.resolver import DependencyResolver

    available = {
        "A.Blender": {"1.0": {"name": "A.Blender", "kind": "winget",
                              "version": "1.0", "checksum": "a"}},
        "B.Blender": {"1.0": {"name": "B.Blender", "kind": "winget",
                              "version": "1.0", "checksum": "b"}},
    }
    lookup = DependencyResolver()._lookup(available)
    assert lookup("blender", "lang") == {}  # ambiguous: no silent pick


def test_resolver_unknown_name_still_empty():
    from nupm.resolver import DependencyResolver

    lookup = DependencyResolver()._lookup({"Git.Git": {"2.47": {
        "name": "Git.Git", "kind": "winget", "version": "2.47",
        "checksum": "c"}}})
    assert lookup("zzz", "lang") == {}
