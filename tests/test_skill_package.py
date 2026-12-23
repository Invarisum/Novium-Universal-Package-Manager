"""Bundled Novium Agent Skill package: registry entry, NUPM install + activation."""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_DIR = ROOT / "registry"


def _entry() -> dict:
    index = json.loads((REGISTRY_DIR / "registry.json").read_text(encoding="utf-8"))
    versions = index["packages"]["novium_agent_skill"]
    return versions["1.1-b1"]


def test_bundled_registry_ships_agent_skill_package():
    entry = _entry()
    assert entry["kind"] == "skill"
    assert entry["protocol"] == "agent-skills"
    archive = REGISTRY_DIR / entry["url"]
    assert archive.is_file()
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == entry["sha256"]
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        assert "novium.json" in names
        assert ".skill/skill.md" in names
        assert ".skill/bin/route-score.py" in names
        assert ".skill/skills/review/SKILL.md" in names
        assert "bin/install.mjs" in names
        assert "registry-options.json" in names
        manifest = json.loads(zf.read("novium.json").decode("utf-8"))
        assert manifest["kind"] == "skill"
        assert manifest["version"] == "1.1-b1"
        assert manifest["ecosystem"]["nupm"]["test"] == "node bin/run-tests.mjs"
        assert "{project}" in manifest["ecosystem"]["nupm"]["install"]


def test_install_activates_skill_in_consuming_project(tmp_path, monkeypatch, capsys):
    if shutil.which("node") is None:
        pytest.skip("node not available for skill activation")
    from nupm import install as install_mod

    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    project = tmp_path / "app"
    project.mkdir()
    (project / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")

    rc = install_mod.execute_install(project, registry_url=str(REGISTRY_DIR),
                                     package_spec="novium_agent_skill", jobs=1)
    assert rc == 0
    out = capsys.readouterr().out
    assert "activated" in out

    # Package landed in the project store.
    store = project / ".novium" / "skills" / "novium_agent_skill" / "1.10-b1"
    if not store.is_dir():
        stores = list((project / ".novium" / "skills" / "novium_agent_skill").iterdir())
        assert stores, "skill store directory missing"
        store = stores[0]
    assert (store / ".skill" / "skill.md").is_file()
    assert (store / "bin" / "install.mjs").is_file()

    # Manifest gained the dependency.
    manifest = json.loads((project / "novium.json").read_text(encoding="utf-8"))
    assert "novium_agent_skill" in manifest.get("dependencies", {})

    # Activation materialized the payload + native mirrors in the project.
    assert (project / ".skill" / "skill.md").is_file()
    assert (project / ".skill" / "router.md").is_file()
    assert len(list((project / ".skill" / "skills").glob("*/SKILL.md"))) == 11
    assert (project / ".skill" / "bin" / "route-score.py").is_file()
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "NOVIUM OPERATOR SKILL" in agents
    assert "## ROUTE FIRST" in agents
    for mirror in ("CLAUDE.md", "GEMINI.md", ".clinerules",
                   ".cursor/rules/operator.mdc", ".windsurf/rules/operator.md",
                   ".opencode/skills/operator/SKILL.md",
                   ".github/copilot-instructions.md"):
        assert (project / mirror).is_file(), mirror
    assert (project / "CLAUDE.md").read_text(encoding="utf-8").strip() == "@AGENTS.md"

    # Memory store created without touching git-tracked templates.
    mem = project / ".novium" / "memory"
    for name in ("index.md", "decisions.md", "learnings.md"):
        assert (mem / name).is_file(), name

    # Agent Skills package is not advertised as an MCP server.
    mcp = json.loads((project / ".novium" / "mcp_registry.json").read_text(encoding="utf-8"))
    assert "novium_agent_skill" not in mcp.get("mcpServers", {})

    # Re-running install refreshes idempotently and keeps existing memory.
    (mem / "decisions.md").write_text("# Novium Decisions\n\nkept-entry\n", encoding="utf-8")
    rc = install_mod.execute_install(project, registry_url=str(REGISTRY_DIR), jobs=1)
    assert rc == 0
    assert "kept-entry" in (mem / "decisions.md").read_text(encoding="utf-8")


def test_skill_handler_activates_declared_command_and_skips_mcp(tmp_path, monkeypatch, capsys):
    from nupm.cache import PackageCache
    from nupm.handlers import get_handler
    from nupm.resolver import ResolvedNode
    from nupm.manifest import SemVer

    project = tmp_path / "proj"
    project.mkdir()
    cache = PackageCache(custom_root=tmp_path / "cache")
    node = ResolvedNode(
        name="demo_skill", version=SemVer(1, 0, 0), kind="skill", source="",
        checksum="x", dependencies={},
        options={"protocol": "agent-skills"},
    )
    handler = get_handler("skill")
    import json as _json
    import sys as _sys
    dest = handler.install(node, project, cache)
    (dest / "novium.json").write_text(_json.dumps({
        "name": "demo_skill", "version": "1.0.0", "kind": "skill",
        "ecosystem": {"nupm": {"install": [
            _sys.executable, "-c",
            "import sys; open(sys.argv[1], 'w').write('ok')",
            "{project}/activated.txt"]}},
    }), encoding="utf-8")
    handler.post_install(project, [node])
    assert (project / "activated.txt").read_text() == "ok"
    mcp = json.loads((project / ".novium" / "mcp_registry.json").read_text(encoding="utf-8"))
    assert "demo_skill" not in mcp["mcpServers"]
    assert "activated" in capsys.readouterr().out


def test_skill_handler_warns_when_activator_missing(tmp_path, monkeypatch, capsys):
    from nupm.cache import PackageCache
    from nupm.handlers import get_handler
    from nupm.resolver import ResolvedNode
    from nupm.manifest import SemVer

    project = tmp_path / "proj"
    project.mkdir()
    cache = PackageCache(custom_root=tmp_path / "cache")
    node = ResolvedNode(
        name="demo_skill", version=SemVer(1, 0, 0), kind="skill", source="",
        checksum="x", dependencies={}, options={"protocol": "agent-skills"},
    )
    handler = get_handler("skill")
    dest = handler.install(node, project, cache)
    (dest / "novium.json").write_text(json.dumps({
        "name": "demo_skill", "version": "1.0.0", "kind": "skill",
        "ecosystem": {"nupm": {"install": ["definitely-not-a-real-tool-xyz", "{project}"]}},
    }), encoding="utf-8")
    handler.post_install(project, [node])
    err = capsys.readouterr().err
    assert "not on" in err or "activate it manually" in err
