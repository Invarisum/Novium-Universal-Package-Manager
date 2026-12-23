"""Hermetic, tmp_path-based coverage tests for manifest/workspace/solver/why.

This file is intentionally isolated from the rest of the suite: every test
creates its own filesystem sandbox and no test reaches the network or the real
checkout.  It targets the branch-heavy corners of the four modules that the
existing suite only exercises partially.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from nupm.manifest import (
    DependencySpec,
    ManifestError,
    NoviumManifest,
    SemVer,
    VersionConstraint,
)
from nupm.solver import (
    SolvedPackage,
    SolverError,
    _available_str,
    _Conflict,
    _explain,
    _normalize_dep_ref,
    _peek_kind,
    _topo_order,
    constraints_used,
    node_key,
    solve,
)
from nupm.why import explain, explain_spec
from nupm.workspace import AuditFinding, WorkspaceManager, WorkspaceMember

# --------------------------------------------------------------------------- helpers


def _md(**overrides):
    data = {"name": "demo", "version": "1.0.0"}
    data.update(overrides)
    return data


def _write_manifest(directory: Path, data=None) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "novium.json"
    target.write_text(json.dumps(_md() if data is None else data), encoding="utf-8")
    return target


def _write_ws(root: Path, members=None, **extra) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    config = {"members": members or {}}
    config.update(extra)
    (root / "novium.workspace.json").write_text(json.dumps(config), encoding="utf-8")


def _lookup(reg):
    def lookup(name, kind):
        return reg.get(name, {})
    return lookup


# ===========================================================================
# manifest.py
# ===========================================================================


def test_semver_parse_forms():
    assert SemVer.parse("1.2.3").tuple() == (1, 2, 3, "", 0)
    assert str(SemVer.parse("1.2.3")) == "1.2.3"
    assert SemVer.parse("2").tuple() == (2, 0, 0, "", 0)
    assert SemVer.parse("2.3").tuple() == (2, 3, 0, "", 0)
    assert SemVer.parse("v1.2.3-alpha.1").tuple() == (1, 2, 3, "alpha.1", 0)
    assert str(SemVer.parse("v1.2.3-alpha.1")) == "1.2.3-alpha.1"
    assert SemVer.parse("V2.0.0").tuple() == (2, 0, 0, "", 0)
    assert SemVer.parse("M4V1").tuple() == (0, 0, 0, "M4V1", 0)
    assert str(SemVer.parse("M4V1")) == "0.0.0-M4V1"
    assert SemVer.parse("1.4-l2").tuple() == (1, 4, 0, "", 2)
    assert str(SemVer.parse("1.4-l2")) == "1.4-l2"
    assert SemVer.parse("v1.4-l2").tuple() == (1, 4, 0, "", 2)
    assert str(SemVer.parse("v1.4-l2")) == "1.4-l2"
    for bad in ("", "not-a-version", "1.2.3.4", "1.2.x", "vM4V1"):
        with pytest.raises(ManifestError, match="Invalid version"):
            SemVer.parse(bad)
    assert SemVer.try_parse("1.2.3") == SemVer(1, 2, 3)
    assert SemVer.try_parse("nope") is None
    assert SemVer.try_parse("1.4-l2") == SemVer(1, 4, 0, "", 2)


def test_semver_precedence_and_hash():
    assert SemVer.parse("1.0.0-9") < SemVer.parse("1.0.0-10")
    assert SemVer.parse("1.0.0-1") < SemVer.parse("1.0.0-alpha")
    assert SemVer.parse("1.0.0-alpha") < SemVer.parse("1.0.0-alpha.1")
    assert SemVer.parse("1.0.0-alpha") < SemVer.parse("1.0.0")
    assert SemVer.parse("1.0.0") > SemVer.parse("1.0.0-rc.1")
    assert SemVer.parse("1.0.0") == SemVer.parse("1.0.0")
    assert SemVer.parse("1.0.0") <= SemVer.parse("1.0.0")
    assert SemVer.parse("1.0.0") >= SemVer.parse("1.0.0")
    assert SemVer.parse("1.0.0").__eq__("not-a-version") is False
    assert len({SemVer.parse("1.0.0"), SemVer.parse("1.0.0")}) == 1

    a = SemVer.parse("1.0.0")
    assert a.cmp(SemVer.parse("0.9.9")) == 1
    assert a.cmp(SemVer.parse("2.0.0")) == -1
    assert a.cmp(SemVer.parse("1.0.0")) == 0


def test_semver_latest_precedence():
    # -l{N} "latest" channel outranks a specific patch in the same major.minor.
    assert SemVer.parse("1.4-l2") > SemVer.parse("1.4.0")
    assert SemVer.parse("1.4.0") < SemVer.parse("1.4-l2")
    assert SemVer.parse("1.4-l2") > SemVer.parse("1.4-l1")
    assert SemVer.parse("1.4-l1") > SemVer.parse("1.4.0")
    assert SemVer.parse("1.4-l2") == SemVer.parse("v1.4-l2")
    assert SemVer.parse("1.4-l2") < SemVer.parse("1.5.0")
    assert SemVer.parse("1.4-l2") > SemVer.parse("1.4.0-rc.1")


def test_version_constraint_operators():
    v = SemVer.parse("1.2.3")
    assert VersionConstraint("").satisfies(v)
    assert VersionConstraint("*").satisfies(v)
    assert VersionConstraint("latest").satisfies(v)
    assert VersionConstraint("=1.2.3").satisfies(v)
    assert not VersionConstraint("=1.2.4").satisfies(v)
    assert VersionConstraint("!=1.2.4").satisfies(v)
    assert not VersionConstraint("!=1.2.3").satisfies(v)
    assert VersionConstraint("==1.2.3").satisfies(v)
    assert VersionConstraint(">=1.2.3").satisfies(v)
    assert VersionConstraint(">1.2.2").satisfies(v)
    assert VersionConstraint("<=1.2.3").satisfies(v)
    assert VersionConstraint("<1.2.4").satisfies(v)
    assert VersionConstraint(">= 1.2.3").satisfies(v)
    assert VersionConstraint("^1.0.0").satisfies(v)
    assert not VersionConstraint("^2.0.0").satisfies(v)
    assert VersionConstraint("^0.2.0").satisfies(SemVer.parse("0.2.9"))
    assert not VersionConstraint("^0.2.0").satisfies(SemVer.parse("0.3.0"))
    assert VersionConstraint("^0.0.3").satisfies(SemVer.parse("0.0.3"))
    assert not VersionConstraint("^0.0.3").satisfies(SemVer.parse("0.0.4"))
    assert VersionConstraint("~1.2.0").satisfies(v)
    assert not VersionConstraint("~1.3.0").satisfies(v)
    assert VersionConstraint("M4V1").satisfies(SemVer.parse("M4V1"))
    assert VersionConstraint("1.2.3").satisfies(v)


def test_version_constraint_compounds_and_private_helpers():
    assert VersionConstraint(">=1.0.0, <2.0.0").satisfies(SemVer.parse("1.5.0"))
    assert not VersionConstraint(">=1.0.0, <2.0.0").satisfies(SemVer.parse("2.0.0"))
    both = VersionConstraint(">=1.0.0 && <2.0.0, !=1.5.0")
    assert both.satisfies(SemVer.parse("1.4.0"))
    assert not both.satisfies(SemVer.parse("1.5.0"))
    either = VersionConstraint("^1.0.0 || ^2.0.0")
    assert either.satisfies(SemVer.parse("2.1.0"))
    assert not either.satisfies(SemVer.parse("3.0.0"))
    assert VersionConstraint._atom("*", SemVer.parse("1.0.0"))
    assert VersionConstraint._atom("latest", SemVer.parse("1.0.0"))
    assert VersionConstraint._atom("", SemVer.parse("1.0.0"))

    wildcard = VersionConstraint("*")
    assert wildcard._conjunction("", SemVer.parse("1.0.0"))
    assert wildcard._split_and("a&&b,c") == ["a", "b", "c"]


def test_version_constraint_rejects_malformed():
    for raw in (",", "||", "abc def", "!!1.0.0"):
        with pytest.raises(ManifestError):
            VersionConstraint(raw)
    with pytest.raises(ManifestError, match="use ','"):
        VersionConstraint(">=1.0.0 <2.0.0")
    with pytest.raises(ManifestError, match="Invalid version constraint atom"):
        VersionConstraint._validate_atom("")


def test_dependency_spec_to_dict():
    assert DependencySpec("a", "1.0.0").to_dict() == {
        "name": "a", "version": "1.0.0", "kind": "lang",
    }
    spec = DependencySpec("b", "^1", kind="cabi", source="url", options={"x": 1})
    assert spec.to_dict() == {
        "name": "b", "version": "^1", "kind": "cabi", "source": "url", "x": 1,
    }


def test_manifest_all_dependencies():
    m = NoviumManifest(
        name="demo",
        dependencies={"lang1": "1.0.0", "lang2": {"version": "2.0.0", "source": "s"}},
        c_dependencies=[{"name": "c1", "version": "1"}],
        model_dependencies=[{"name": "m1"}],
        dataset_dependencies=[{"name": "d1", "version": "3", "source": "ds"}],
        python_dependencies={"py1": "1", "py2": {"version": "2", "source": "p"}},
        crate_dependencies={"cr1": "1", "cr2": {"version": "2", "source": "c"}},
        skill_dependencies=[{"name": "sk1"}],
        hardware_profiles=[{"name": "hw1", "version": "9"}],
    )
    specs = {(s.kind, s.name): s for s in m.all_dependencies()}
    assert len(specs) == 11
    assert specs[("lang", "lang2")].requirement == "2.0.0"
    assert specs[("lang", "lang2")].source == "s"
    assert specs[("lang", "lang1")].source == ""
    assert specs[("cabi", "c1")].requirement == "1"
    assert specs[("model", "m1")].requirement == "*"
    assert specs[("dataset", "d1")].source == "ds"
    assert specs[("python", "py2")].source == "p"
    assert specs[("crate", "cr2")].requirement == "2"
    assert specs[("skill", "sk1")].options == m.skill_dependencies[0]
    assert specs[("hardware", "hw1")].requirement == "9"


def test_manifest_serialization_roundtrip():
    m = NoviumManifest(
        name="demo", version="v1.2.3", kind="cabi", description="d",
        license="Apache-2.0", authors=["a"], repository="http://r",
        dependencies={"x": "1"}, c_dependencies=[{"name": "c"}],
        model_dependencies=[{"name": "m"}], dataset_dependencies=[{"name": "d"}],
        python_dependencies={"p": "1"}, crate_dependencies={"cr": "1"},
        skill_dependencies=[{"name": "sk"}], hardware_profiles=[{"name": "hw"}],
        profile_dependencies={"x": "default"}, profiles={"default": ["x"]},
        build={"target": "x"}, exports={"a": 1}, ecosystem={"stress": {"suite": "s"}},
    )
    data = m.to_dict()
    assert data["version"] == "v1.2.3"
    assert data["kind"] == "cabi"
    assert data["profile_dependencies"] == {"x": "default"}
    assert data["profiles"] == {"default": ["x"]}
    assert data["ecosystem"] == {"stress": {"suite": "s"}}
    text = m.to_json()
    assert text.endswith("\n")
    assert m.semver == SemVer.parse("1.2.3")
    assert NoviumManifest.from_dict(json.loads(text)) == m

    minimal = NoviumManifest(name="demo").to_dict()
    assert minimal == {
        "name": "demo", "version": "0.1.0", "edition": "2024", "license": "MIT",
        "build": {"target": "native", "profile": "debug"},
    }
    optional = NoviumManifest(name="demo", license="", build={}).to_dict()
    assert "license" not in optional and "build" not in optional


@pytest.mark.parametrize("name,version", [
    ("", "1.0.0"), (0, "1.0.0"), ("bad/name", "1.0.0"), ("bad\\name", "1.0.0"),
    ("bad..name", "1.0.0"), ("bad\x00name", "1.0.0"), ("1bad", "1.0.0"),
    ("demo", ""), ("demo", "abc"),
])
def test_manifest_validate_rejects(name, version):
    with pytest.raises(ManifestError):
        NoviumManifest(name=name, version=version).validate()


def test_manifest_validate_accepts():
    for version in ("1.0.0", "v1.2.3", "M4V1"):
        NoviumManifest(name="demo", version=version).validate()


def test_manifest_from_dict_errors():
    with pytest.raises(ManifestError, match="non-empty string"):
        NoviumManifest.from_dict({})
    with pytest.raises(ManifestError, match="non-empty string"):
        NoviumManifest.from_dict({"name": 5, "version": "1"})
    with pytest.raises(ManifestError, match="'version'"):
        NoviumManifest.from_dict({"name": "demo"})


def test_manifest_load_paths(tmp_path):
    d = tmp_path / "proj"
    _write_manifest(d)
    assert NoviumManifest.load(d).name == "demo"
    assert NoviumManifest.load(d / "novium.json").name == "demo"

    d2 = tmp_path / "proj2"
    d2.mkdir()
    (d2 / "nupm.json").write_text(json.dumps(_md(name="fallback")), encoding="utf-8")
    assert NoviumManifest.load(d2).name == "fallback"


def test_manifest_load_failures(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ManifestError, match="No manifest found"):
        NoviumManifest.load(empty)
    with pytest.raises(ManifestError, match="not found"):
        NoviumManifest.load(tmp_path / "nope.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(ManifestError, match="Invalid JSON"):
        NoviumManifest.load(bad)

    arr = tmp_path / "arr.json"
    arr.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ManifestError, match="JSON object"):
        NoviumManifest.load(arr)

    target = _write_manifest(tmp_path / "readerr", _md())
    original = Path.read_text

    def boom(self, *args, **kwargs):
        if self.name == "novium.json":
            raise OSError("disk error")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", boom)
    with pytest.raises(ManifestError, match="Could not read"):
        NoviumManifest.load(target)


def test_manifest_save_default_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    saved = NoviumManifest(name="demo").save()
    assert saved == tmp_path / "novium.json"
    assert saved.is_file()


# ===========================================================================
# workspace.py
# ===========================================================================


def test_workspace_root_discovery(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    _write_ws(root)
    nested = root / "a" / "b"
    nested.mkdir(parents=True)
    assert WorkspaceManager(root).root == root.resolve()
    assert WorkspaceManager(nested).root == root.resolve()
    monkeypatch.chdir(root)
    assert WorkspaceManager().root == root.resolve()
    bare = tmp_path / "bare"
    bare.mkdir()
    assert WorkspaceManager(bare).root == bare.resolve()


def test_workspace_members_and_autodiscovery(tmp_path):
    root = tmp_path / "ws"
    members = {
        "rt": {
            "path": "runtime", "role": "core", "provides": ["rt-abi"],
            "dependsOn": ["language"], "version": "1.0.0",
        },
        "language": {"path": "members/lang", "depends_on": ["rt"]},
        "ghost": {"path": "missing", "optional": True},
        "broken": {"path": "broken"},
    }
    _write_ws(root, members)
    _write_manifest(root / "runtime", _md(name="runtime-pkg", ecosystem={"stress": {"suite": "s"}}))
    _write_manifest(root / "members" / "lang", _md(name="language"))
    (root / "broken").mkdir()
    (root / "broken" / "novium.json").write_text("{bad", encoding="utf-8")
    _write_manifest(root / "Extra Tool", _md(name="extra"))
    (root / "CMake Project").mkdir()
    (root / "CMake Project" / "CMakeLists.txt").write_text("", encoding="utf-8")
    (root / "cargo_pkg").mkdir()
    (root / "cargo_pkg" / "Cargo.toml").write_text("", encoding="utf-8")
    (root / ".hidden").mkdir()
    (root / "plain").mkdir()

    ws = WorkspaceManager(root)
    assert {"rt", "language", "ghost", "broken", "extra_tool", "cmake_project",
            "cargo_pkg"} <= set(ws.members)
    assert "runtime" not in ws.members  # registered path is not re-discovered
    assert ".hidden" not in ws.members and "plain" not in ws.members
    assert ws.members["rt"].manifest.name == "runtime-pkg"
    assert ws.members["rt"].role == "core"
    assert ws.members["rt"].provides == ["rt-abi"]
    assert ws.members["rt"].depends_on == ["language"]
    assert ws.members["language"].manifest.name == "language"
    assert ws.members["language"].depends_on == ["rt"]
    assert ws.members["ghost"].optional is True
    assert ws.members["ghost"].manifest is None
    assert not ws.members["ghost"].path.is_dir()
    assert ws.members["broken"].manifest is None
    assert ws.members["extra_tool"].role == "discovered"
    assert ws.members["extra_tool"].manifest.name == "extra"
    assert ws.members["cmake_project"].manifest is None
    assert ws.members["cargo_pkg"].manifest is None


def test_workspace_bad_config(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "novium.workspace.json").write_text("not json", encoding="utf-8")
    ws = WorkspaceManager(root)
    assert ws.config == {}
    assert ws.members == {}


def test_workspace_discovery_resolve_error(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    _write_ws(root)
    _write_manifest(root / "badresolve", _md(name="bad"))
    original = Path.resolve

    def flaky(self, *args, **kwargs):
        if self.name == "badresolve":
            raise OSError("cannot resolve")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", flaky)
    ws = WorkspaceManager(root)
    assert "badresolve" not in ws.members


def test_workspace_audit_minimal(tmp_path):
    root = tmp_path / "bare"
    root.mkdir()
    ws = WorkspaceManager(root)
    findings = ws.audit()
    titles = {f.title for f in findings}
    assert {"Missing novium.workspace.json", "Missing Runtime C ABI Header",
            "Missing Emulator AI-ISA Header", "Stress framework directory missing",
            "Universal package manager entrypoint missing"} <= titles
    assert all(isinstance(f, AuditFinding) for f in findings)


def test_workspace_audit_rich(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root, {
        "runtime": {"path": "runtime", "version": "9.9.9"},
        "lifestyle": {"path": "lifestyle", "version": "1.0.0"},
        "mind": {"path": "mind", "version": "5.0.0", "optional": True},
        "upm": {"path": "upm", "version": "1.0.0"},
        "test-framework": {"path": "tf"},
        "emulator": {"path": "emu"},
    })
    _write_manifest(root / "runtime", _md(name="runtime-pkg"))
    _write_manifest(root / "upm", _md(name="upm-pkg", ecosystem={"stress": {"suite": "s"}}))
    (root / "upm" / "STRESS_REPORT.md").write_text("", encoding="utf-8")
    (root / "tf").mkdir()
    (root / "tf" / "novium.json").write_text("{bad", encoding="utf-8")
    (root / "emu").mkdir()
    (root / "emu" / "CMakeLists.txt").write_text("", encoding="utf-8")
    rt_inc = root / "Novium Runtime" / "include"
    rt_inc.mkdir(parents=True)
    (rt_inc / "novium_runtime_abi.h").write_text("", encoding="utf-8")
    (root / "Novium Test framework").mkdir()
    pkg = root / "Novium Universal Package Manager"
    pkg.mkdir()
    (pkg / "novium-upm.py").write_text("", encoding="utf-8")
    (root / "Extra Code").mkdir()
    (root / "Extra Code" / "CMakeLists.txt").write_text("", encoding="utf-8")
    (root / "README.md").write_text(
        "`Runtime` 1.2.3\n`Emulator` 2.0.0\n`Language` 3.0.0\n"
        "`GHE` 9.9.9\n`NoviumMind` 5.0.0\n",
        encoding="utf-8",
    )

    findings = WorkspaceManager(root).audit()
    titles = [f.title for f in findings]
    assert "Version drift in Runtime" in titles
    assert "Version drift in GHE" in titles
    assert "Version drift in NoviumMind" not in titles
    assert "Missing Runtime C ABI Header" not in titles
    assert "Missing Emulator AI-ISA Header" in titles
    assert "No stress hook in runtime manifest" in titles
    assert "No nupm hook in runtime manifest" in titles
    assert "Missing STRESS_REPORT.md for runtime" in titles
    assert "No stress hook in upm manifest" not in titles
    assert "No nupm hook in upm manifest" not in titles
    assert "Missing STRESS_REPORT.md for upm" not in titles
    assert "Member directory missing: lifestyle" in titles
    assert "Optional member not present: mind" in titles
    assert "Invalid novium.json for test-framework" in titles
    assert "Missing novium.json for emulator" in titles
    assert "Missing novium.json for extra_code" in titles
    assert "Stress framework directory missing" not in titles
    assert "Universal package manager entrypoint missing" not in titles
    assert "Missing novium.workspace.json" not in titles


def test_workspace_audit_headers_present(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root)
    (root / "Novium Runtime" / "include").mkdir(parents=True)
    (root / "Novium Runtime" / "include" / "novium_runtime_abi.h").write_text("", encoding="utf-8")
    emu_inc = root / "Novium Emulator" / "include" / "aiasm"
    emu_inc.mkdir(parents=True)
    (emu_inc / "aism.h").write_text("", encoding="utf-8")
    (root / "Novium Test framework").mkdir()
    pkg = root / "Novium Universal Package Manager"
    pkg.mkdir()
    (pkg / "novium-upm.py").write_text("", encoding="utf-8")
    assert WorkspaceManager(root).audit() == []


def test_workspace_sync(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root, {"runtime": {"path": "runtime"}})
    _write_manifest(root / "runtime", _md(name="runtime-pkg"))
    (root / "Novium Runtime" / "include").mkdir(parents=True)
    (root / "Novium Runtime" / "build").mkdir()
    (root / "Novium Emulator" / "include").mkdir(parents=True)
    upm = root / "Novium Universal Package Manager"
    upm.mkdir()
    tf = root / "Novium Test framework"
    tf.mkdir()
    (root / "NoviumMind" / "noivum-mind main").mkdir(parents=True)

    result = WorkspaceManager(root).sync()
    assert result["status"] == "synchronized"
    assert result["members"] == 1
    assert str(root / "Novium Runtime" / "include") in result["linked_includes"]
    assert str(root / "Novium Emulator" / "include") in result["linked_includes"]
    assert str(root / "Novium Runtime" / "build") in result["linked_libraries"]
    assert not any("Emulator" in p for p in result["linked_libraries"])
    assert (root / ".novium-cdeps.json").is_file()
    assert (root / "runtime" / ".novium-cdeps.json").is_file()
    py_paths = (root / ".novium" / "python-path.txt").read_text(encoding="utf-8")
    assert str(upm) in py_paths and str(tf) in py_paths
    assert "noivum-mind main" in py_paths


def test_workspace_sync_tolerates_io_errors(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    _write_ws(root)
    ws = WorkspaceManager(root)

    class BadPath:
        def is_dir(self):
            return True

        def resolve(self):
            raise OSError("cannot resolve")

    ws.members["bad"] = WorkspaceMember(key="bad", path=BadPath())
    ws.members["absent"] = WorkspaceMember(key="absent", path=root / "absent")
    original = Path.write_text

    def flaky(self, *args, **kwargs):
        if self.name == ".novium-cdeps.json":
            raise OSError("read-only")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", flaky)
    result = ws.sync()
    assert result["cdeps_written"] == []
    assert (root / ".novium" / "python-path.txt").is_file()


def test_workspace_build_all_and_selected(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root)
    ws = WorkspaceManager(root)
    for key in ("runtime", "emulator", "language", "aicompiler", "extra"):
        (root / key).mkdir()
        ws.members[key] = WorkspaceMember(key=key, path=root / key)
    ws.members["virt"] = WorkspaceMember(key="virt", path=root / "virt")  # dir absent

    built = ws.build_all(profile="debug")
    assert list(built) == ["runtime", "emulator", "language", "aicompiler"]
    assert all(r.success and r.returncode == 0 for r in built.values())
    selected = ws.build_selected(["extra", "missing", "runtime"], profile="debug")
    assert set(selected) == {"extra", "runtime"}
    assert all(r.success for r in selected.values())


def test_workspace_member_graph(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root)
    ws = WorkspaceManager(root)
    ws.members = {
        "runtime": WorkspaceMember(
            key="runtime", path=root / "runtime",
            manifest=NoviumManifest(name="runtime-pkg"), provides=["rt-abi"],
        ),
        "language": WorkspaceMember(
            key="language", path=root / "language",
            manifest=NoviumManifest(name="language-pkg"), depends_on=["runtime"],
        ),
        "tools": WorkspaceMember(
            key="tools", path=root / "tools",
            manifest=NoviumManifest(
                name="tools-pkg", dependencies={"tools-pkg": "1"},
                c_dependencies=[{"name": "rt-abi", "version": "1"}],
            ),
            depends_on=["tools", "ghost"],
        ),
        "app": WorkspaceMember(
            key="app", path=root / "app",
            manifest=NoviumManifest(name="app", dependencies={"language-pkg": "1"}),
        ),
        "nonmanifest": WorkspaceMember(
            key="nonmanifest", path=root / "nonmanifest", depends_on=["runtime"],
        ),
    }
    edges = ws.member_graph()
    assert edges["nonmanifest"] == ["runtime"]
    assert edges["runtime"] == []
    assert edges["language"] == ["runtime"]
    assert edges["tools"] == ["runtime"]
    assert edges["app"] == ["language"]


def test_workspace_topo_order(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    _write_ws(root)
    ws = WorkspaceManager(root)
    monkeypatch.setattr(ws, "member_graph", lambda: {"a": ["b"], "b": ["c"], "c": [], "lonely": []})
    assert ws.topo_order() == ["c", "b", "a", "lonely"]

    monkeypatch.setattr(ws, "member_graph", lambda: {"a": ["ghost"]})
    assert ws.topo_order() == ["a"]

    monkeypatch.setattr(ws, "member_graph", lambda: {"a": ["b"], "b": ["a"]})
    assert ws.topo_order() == ["b", "a"]


def test_workspace_render_graph(tmp_path):
    root = tmp_path / "ws"
    _write_ws(root)
    ws = WorkspaceManager(root)
    edges = {"b": ["a"], "a": []}
    assert json.loads(ws._render_graph(edges, "json")) == {"members": edges}
    mermaid = ws._render_graph(edges, "mermaid")
    assert mermaid.startswith("graph LR") and "  b --> a" in mermaid
    dot = ws._render_graph(edges, "dot")
    assert "digraph novium_workspace {" in dot and '  "b" -> "a";' in dot
    assert ws._render_graph(edges, "unknown") == dot


# ===========================================================================
# solver.py
# ===========================================================================


def test_solver_node_key_and_package_key():
    assert node_key("", "X") == "lang:X"
    assert node_key("CABI", "Runtime") == "cabi:Runtime"
    pkg = SolvedPackage(name="X", version=SemVer.parse("1.0.0"), kind="lang", source="", checksum="")
    assert pkg.key == "lang:X"


def test_solver_conflict_ranks():
    assert _Conflict("k", "r", "s", "not_found").rank == 0
    assert _Conflict("k", "r", "s", "no_version").rank == 1
    assert _Conflict("k", "r", "s", "conflict").rank == 2


def test_solver_helper_functions():
    assert _normalize_dep_ref("cabi:runtime", "lang") == ("cabi", "runtime")
    assert _normalize_dep_ref("python:requests", "lang") == ("python", "requests")
    assert _normalize_dep_ref("bogus:name", "lang") == ("lang", "bogus:name")
    assert _normalize_dep_ref("cabi:", "lang") == ("lang", "cabi:")
    assert _normalize_dep_ref("plain", "cabi") == ("cabi", "plain")

    assert _peek_kind({"1.0.0": {"kind": "CABI"}}, "lang") == "cabi"
    assert _peek_kind({"1.0.0": {"no": "kind"}}, "lang") == "lang"
    assert _peek_kind({"1.0.0": "not-a-dict"}, "lang") == "lang"
    assert _peek_kind("not-a-dict", "lang") == "lang"

    assert _available_str({}) == "[]"
    assert _available_str("bad") == "[]"
    assert _available_str({"2.0.0": {}, "1.0.0": {}}) == "[1.0.0, 2.0.0]"


def test_solver_explain_messages():
    def lookup(name, kind):
        return {"1.0.0": {}}

    assert "no version combination" in _explain([], lookup)
    assert "not found" in _explain([_Conflict("lang:x", "1", "root", "not_found")], lookup)
    msg = _explain([_Conflict("lang:x", ">=2", "root", "no_version")], lookup)
    assert "No available version" in msg and "1.0.0" in msg
    msg = _explain(
        [_Conflict("lang:x", "=1", "root", "conflict"),
         _Conflict("lang:x", "=2", "dep@1", "conflict")], lookup,
    )
    assert "Version conflict" in msg and "=1" in msg and "=2" in msg


def test_solver_newest_first_and_backtracking():
    reg = {
        "A": {
            "1.0.0": {"kind": "lang", "dependencies": {"B": "^1.0.0"}},
            "2.0.0": {"kind": "lang", "dependencies": {"B": "^2.0.0"}},
        },
        "B": {
            "1.0.0": {"kind": "lang"}, "1.5.0": {"kind": "lang"},
            "2.0.0": {"kind": "lang"},
        },
    }
    result = solve(
        [DependencySpec("A", "*"), DependencySpec("B", "^1.0.0")], _lookup(reg))
    assert result.chosen_by_key["lang:A"] == SemVer.parse("1.0.0")
    assert result.chosen_by_key["lang:B"] == SemVer.parse("1.5.0")

    greedy = solve([DependencySpec("B", "*")], _lookup(reg))
    assert greedy.chosen_by_key["lang:B"] == SemVer.parse("2.0.0")


def test_solver_already_chosen_satisfied_and_conflict():
    reg = {"B": {"1.0.0": {"kind": "lang"}, "2.0.0": {"kind": "lang"}}}
    result = solve(
        [DependencySpec("B", "*"), DependencySpec("B", "^1.0.0")], _lookup(reg))
    assert result.chosen_by_key["lang:B"] == SemVer.parse("1.0.0")


def test_solver_unsat_paths():
    with pytest.raises(SolverError, match="not found"):
        solve([DependencySpec("ghost", "1")], _lookup({}))
    with pytest.raises(SolverError, match="No available version"):
        solve([DependencySpec("B", "^3")], _lookup({"B": {"1.0.0": {"kind": "lang"}}}))
    with pytest.raises(SolverError, match="Version conflict"):
        solve(
            [DependencySpec("B", "=1.0.0"), DependencySpec("B", "=2.0.0")],
            _lookup({"B": {"1.0.0": {"kind": "lang"}, "2.0.0": {"kind": "lang"}}}),
        )


def test_solver_local_source_candidates():
    result = solve([DependencySpec("local", "9.9.9", source="./x")], _lookup({}))
    assert result.chosen_by_key["lang:local"] == SemVer.parse("9.9.9")
    fallback = solve(
        [DependencySpec("local", "*", options={"path": "x"})], _lookup({}))
    assert fallback.chosen_by_key["lang:local"] == SemVer(1, 0, 0)


def test_solver_candidate_filtering_and_metadata():
    reg = {"X": {
        1: {"kind": "lang"},
        "bad-version": {"kind": "lang"},
        "1.0.0": "not-a-dict",
        "2.0.0": {"kind": "lang", "source": "u", "sha256": "h"},
    }}
    result = solve([DependencySpec("X", "*")], _lookup(reg))
    assert result.chosen_by_key["lang:X"] == SemVer.parse("2.0.0")
    node = result.packages[0]
    assert node.source == "u" and node.checksum == "h"

    reg2 = {"Y": {"1.0.0": {"url": "from-url"}}}
    result2 = solve(
        [DependencySpec("Y", "1", options={"sha256": "opt-h", "flag": 1})], _lookup(reg2))
    node2 = result2.packages[0]
    assert node2.source == "from-url" and node2.checksum == "opt-h"
    assert node2.options["flag"] == 1


def test_solver_kind_normalization_and_dep_refs():
    reg = {
        "app": {"1.0.0": {"kind": "lang", "dependencies": {"cabi:rt": "1.0.0"}}},
        "rt": {"1.0.0": {"kind": "CABI", "source": "r"}},
    }
    result = solve([DependencySpec("app", "1")], _lookup(reg))
    assert set(result.chosen_by_key) == {"lang:app", "cabi:rt"}


def test_solver_cycle():
    reg = {
        "a": {"1.0.0": {"dependencies": {"b": "1.0.0"}}},
        "b": {"1.0.0": {"dependencies": {"a": "1.0.0"}}},
    }
    with pytest.raises(SolverError, match="Circular dependency"):
        solve([DependencySpec("a", "1")], _lookup(reg))


def test_solver_step_budget():
    with pytest.raises(SolverError, match=r"exceeded .* search steps"):
        solve(
            [DependencySpec("x", "1")], _lookup({"x": {"1.0.0": {}}}), max_steps=0)


def test_solver_notes_and_topo_ordering():
    reg = {
        "left": {"1.0.0": {"dependencies": {"shared": "^1.0.0"}}},
        "right": {"1.0.0": {"dependencies": {"shared": "^1.2.0"}}},
        "shared": {"1.0.0": {}, "1.3.0": {}, "2.0.0": {}},
    }
    result = solve([DependencySpec("left", "*"), DependencySpec("right", "*")], _lookup(reg))
    assert result.chosen_by_key["lang:shared"] == SemVer.parse("1.3.0")
    assert any("lang:shared" in note for note in result.notes)
    assert [p.name for p in result.packages] == ["shared", "left", "right"]


def test_solver_topo_name_fallback():
    # An explicit kind must not link across domains (cabi:b is not lang:b).
    reg = {
        "a": {"1.0.0": {"dependencies": {"cabi:b": "1.0.0"}}},
        "b": {"1.0.0": {"kind": "lang"}},
    }
    result = solve([DependencySpec("a", "1"), DependencySpec("b", "1")], _lookup(reg))
    assert [p.name for p in result.packages] == ["a", "b"]

    # An unqualified dependency may fall back to a name match.
    reg2 = {
        "a": {"1.0.0": {"dependencies": {"b": "1.0.0"}}},
        "b": {"1.0.0": {"kind": "lang"}},
    }
    result2 = solve([DependencySpec("a", "1"), DependencySpec("b", "1")],
                    _lookup(reg2))
    names = [p.name for p in result2.packages]
    assert names.index("b") < names.index("a")


def test_constraints_used_and_empty_topo():
    node = SolvedPackage(
        name="x", version=SemVer(1, 0, 0), kind="lang", source="", checksum="",
        dependencies={"cabi:y": "1"},
    )
    assert constraints_used({"k": node}) == {"cabi:y": ["1"]}
    assert _topo_order({}) == []

    unknown = SolvedPackage(
        name="x", version=SemVer(1, 0, 0), kind="lang", source="", checksum="",
        dependencies={"ghost": "1"},
    )
    assert _topo_order({"lang:x": unknown}) == [unknown]


# ===========================================================================
# why.py
# ===========================================================================


def _why_project(directory: Path, **overrides) -> Path:
    _write_manifest(directory, _md(**overrides))
    return directory


def _run_why(spec, project, index, cache=None):
    with mock.patch("nupm.why._load_registry_index", return_value=index), \
         mock.patch("nupm.cache.PackageCache.list_packages", return_value=cache or []):
        return explain_spec(spec, project)


def _run_why_text(spec, project, index):
    with mock.patch("nupm.why._load_registry_index", return_value=index), \
         mock.patch("nupm.cache.PackageCache.list_packages", return_value=[]):
        return explain(spec, project)


def test_why_satisfiable_direct_and_prefixed(tmp_path):
    project = _why_project(tmp_path, dependencies={"pkg": "*"})
    index = {"pkg": {"1.0.0": {"kind": "lang", "dependencies": {}}}}
    data = _run_why("pkg@1.0.0", project, index)
    assert data["satisfiable"] is True
    assert data["plan"] == ["lang:pkg@1.0.0"]

    prefixed = {"lang:pkg": {"1.0.0": {"kind": "lang", "dependencies": {}}}}
    assert _run_why("pkg@1.0.0", project, prefixed)["satisfiable"] is True


def test_why_cache_entries(tmp_path):
    project = _why_project(tmp_path)
    cached = SimpleNamespace(
        name="cached", version="1.0.0", kind="lang", path=tmp_path / "cached",
        checksum="abc", metadata={"dependencies": {}},
    )
    data = _run_why("cached@1.0.0", project, {}, cache=[cached])
    assert data["satisfiable"] is True
    assert "lang:cached@1.0.0" in data["plan"]


def test_why_cache_failure_is_tolerated(tmp_path, monkeypatch):
    project = _why_project(tmp_path)

    class BrokenCache:
        def list_packages(self):
            raise RuntimeError("cache down")

    monkeypatch.setattr("nupm.cache.PackageCache", BrokenCache)
    with mock.patch("nupm.why._load_registry_index", return_value={}):
        data = explain_spec("ghost@1.0.0", project)
    assert data["satisfiable"] is False and "not found" in data["reason"]


def test_why_unsat_paths(tmp_path):
    conflict_project = _why_project(tmp_path / "conflict", dependencies={"consumer": "*"})
    index = {
        "consumer": {"1.0.0": {"kind": "lang", "dependencies": {"pkg": "=2.0.0"}}},
        "pkg": {
            "1.0.0": {"kind": "lang", "dependencies": {}},
            "2.0.0": {"kind": "lang", "dependencies": {}},
        },
    }
    data = _run_why("pkg@1.0.0", conflict_project, index)
    assert data["satisfiable"] is False and "Version conflict" in data["reason"]

    no_version_project = _why_project(tmp_path / "noversion", dependencies={"pkg": "*"})
    data2 = _run_why("pkg@9.9.9", no_version_project,
                     {"pkg": {"1.0.0": {"kind": "lang", "dependencies": {}}}})
    assert data2["satisfiable"] is False and "No available version" in data2["reason"]


def test_why_no_pin_variants(tmp_path):
    project = _why_project(tmp_path, dependencies={"pkg": "1.0.0"})
    index = {"pkg": {"1.0.0": {"kind": "lang", "dependencies": {}}}}
    assert _run_why("pkg", project, index)["satisfiable"] is True
    assert _run_why("pkg@latest", project, index)["satisfiable"] is True
    assert _run_why("pkg@v1.0.0", project, index)["satisfiable"] is True


def test_why_human_output(tmp_path):
    project = _why_project(tmp_path, dependencies={"pkg": "*"})
    index = {"pkg": {"1.0.0": {"kind": "lang", "dependencies": {}}}}
    text = _run_why_text("pkg@1.0.0", project, index)
    assert "is compatible with the current manifest" in text
    assert "Resolution:" in text and "  - lang:pkg@1.0.0" in text
    bad = _run_why_text("pkg@1.0.0", project, {})
    assert "Try relaxing one of the conflicting constraints" in bad
