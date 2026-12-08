"""Hermetic tests for the NUPM project scaffolding templates."""

import json
from datetime import date
from pathlib import Path

import pytest

from nupm.templates import (
    TEMPLATES,
    TemplateError,
    TemplateInfo,
    create_project,
    describe_template,
    list_templates,
    render,
)

REQUIRED = ("lang", "python", "cabi", "rust", "workspace")
_MANIFEST_KIND = {"lang": "lang", "python": "python", "cabi": "cabi", "rust": "crate"}
_PLACEHOLDERS = ("{project_name}", "{version}", "{year}", "{module}", "{include_guard}")


def test_render_keeps_extra_values():
    files = render("lang", "app", values={"custom": 42})
    assert files


def test_atomic_write_failure_cleans_up(tmp_path, monkeypatch):
    from nupm import templates

    destination = tmp_path / "out.txt"

    def failing_replace(src, dst):
        raise OSError("read-only")

    monkeypatch.setattr(templates.os, "replace", failing_replace)
    with pytest.raises(TemplateError, match="cannot write"):
        templates._atomic_write(destination, "data")
    assert not list(tmp_path.glob(".nupm-tmp-*"))


def test_create_project_target_is_a_file(tmp_path):
    target = tmp_path / "file"
    target.write_text("x", encoding="utf-8")
    with pytest.raises(TemplateError, match="cannot create target directory"):
        create_project("lang", "app", target)


def test_registry_shape():
    assert set(REQUIRED) <= set(TEMPLATES)
    assert issubclass(TemplateError, RuntimeError)
    for name in REQUIRED:
        info = TEMPLATES[name]
        assert isinstance(info, TemplateInfo)
        assert info.name == name
        assert info.description
        assert info.files
        for rel_path in info.files:
            assert rel_path
            assert not rel_path.startswith(("/", "\\"))
            assert ".." not in Path(rel_path).parts


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("lang", {"novium.json", "hello.nvm", "README.md"}),
        ("python", {"novium.json", "pyproject.toml", "demo_app/__init__.py", "README.md"}),
        ("cabi", {"novium.json", "include/demo_app.h", "src/demo_app.c",
                  "CMakeLists.txt", "README.md"}),
        ("rust", {"novium.json", "Cargo.toml", "src/main.rs", "README.md"}),
        ("workspace", {"novium.workspace.json", "README.md",
                       "demo_app-core/novium.json", "demo_app-cli/novium.json"}),
    ],
)
def test_render_expected_files(template, expected):
    rendered = render(template, "demo-app", version="3.2.1", year="1999")
    assert set(rendered) == expected
    for content in rendered.values():
        assert content.strip()
        for token in _PLACEHOLDERS:
            assert token not in content


@pytest.mark.parametrize("template", tuple(_MANIFEST_KIND))
def test_manifest_is_real_json(template):
    rendered = render(template, "demo-app", version="2.0.0", year=2020)
    data = json.loads(rendered["novium.json"])
    assert data["name"] == "demo-app"
    assert data["version"] == "2.0.0"
    assert data["edition"] == "2024"
    assert data["kind"] == _MANIFEST_KIND[template]


def test_template_contents_are_real():
    lang = render("lang", "demo")
    assert 'print("Hello from demo!")' in lang["hello.nvm"]

    python = render("python", "demo")
    assert 'name = "demo"' in python["pyproject.toml"]
    assert '__version__ = "0.1.0"' in python["demo/__init__.py"]

    cabi = render("cabi", "demo")
    assert "#ifndef NOVIUM_DEMO_H" in cabi["include/demo.h"]
    assert "int demo_add(int a, int b)" in cabi["src/demo.c"]
    assert "add_library(demo STATIC src/demo.c)" in cabi["CMakeLists.txt"]

    rust = render("rust", "demo")
    assert 'edition = "2021"' in rust["Cargo.toml"]
    assert 'println!("Hello from demo!");' in rust["src/main.rs"]


def test_workspace_members_are_declared():
    rendered = render("workspace", "demo-app", version="1.2.3")
    config = json.loads(rendered["novium.workspace.json"])
    assert config["workspace"] == "demo-app"
    assert config["version"] == "1.2.3"
    assert set(config["members"]) == {"demo_app-core", "demo_app-cli"}
    for key, member in config["members"].items():
        assert member["path"] == key
        manifest = json.loads(rendered[key + "/novium.json"])
        assert manifest["name"] == "demo-app-" + key.rsplit("-", 1)[-1]


def test_render_defaults_and_overrides():
    default = render("lang", "alpha")
    assert '"version": "0.1.0"' in default["novium.json"]
    assert str(date.today().year) in default["README.md"]

    overridden = render("lang", "beta", version="7.8.9", year=2001)
    assert '"version": "7.8.9"' in overridden["novium.json"]
    assert "2001" in overridden["README.md"]
    assert "beta" in overridden["hello.nvm"]


def test_render_does_not_mutate_templates():
    before = {name: dict(info.files) for name, info in TEMPLATES.items()}
    render("lang", "demo", version="9.9.9")
    assert {name: dict(info.files) for name, info in TEMPLATES.items()} == before


def test_module_name_is_sanitized():
    paths = set(render("python", "My Cool-App"))
    assert "My_Cool_App/__init__.py" in paths


def test_empty_project_name_rejected():
    with pytest.raises(TemplateError, match="project_name"):
        render("lang", "   ")


@pytest.mark.parametrize("name", ["nope", ""])
def test_render_unknown_template(name):
    with pytest.raises(TemplateError, match="unknown template"):
        render(name, "demo")


def test_describe_unknown_template():
    with pytest.raises(TemplateError, match="unknown template"):
        describe_template("missing")


def test_create_unknown_template_does_not_create_dir(tmp_path):
    target = tmp_path / "never"
    with pytest.raises(TemplateError, match="unknown template"):
        create_project("missing", "demo", target)
    assert not target.exists()


def test_list_and_describe():
    names = list_templates()
    assert names == sorted(names)
    assert set(names) >= set(REQUIRED)
    for name in names:
        text = describe_template(name)
        assert text.startswith(name + ":")
        assert TEMPLATES[name].description in text


@pytest.mark.parametrize("template", REQUIRED)
def test_create_project_writes_rendered_files(template, tmp_path):
    expected = render(template, "demo-app")
    target = tmp_path / "demo"
    written = create_project(template, "demo-app", target)

    assert target.is_dir()
    assert len(written) == len(expected)
    assert set(written) == {target / rel for rel in expected}
    assert all(path.is_file() for path in written)
    for rel_path, content in expected.items():
        assert (target / rel_path).read_text(encoding="utf-8") == content
    assert not list(target.rglob(".nupm-tmp-*"))


def test_create_project_refuses_overwrite_unless_force(tmp_path):
    target = tmp_path / "demo"
    target.mkdir()
    existing = target / "novium.json"
    existing.write_text("SENTINEL", encoding="utf-8")

    with pytest.raises(TemplateError, match="refusing to overwrite"):
        create_project("lang", "demo", target)
    assert existing.read_text(encoding="utf-8") == "SENTINEL"
    assert not (target / "hello.nvm").exists()

    written = create_project("lang", "demo", target, force=True)
    assert existing in written
    assert json.loads(existing.read_text(encoding="utf-8"))["name"] == "demo"
    assert (target / "hello.nvm").is_file()


def test_force_overwrites_all_existing_files(tmp_path):
    expected = render("cabi", "demo-app")
    target = tmp_path / "demo"
    for rel_path in expected:
        destination = target / rel_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("OLD", encoding="utf-8")
    unrelated = target / "KEEP.txt"
    unrelated.write_text("keep", encoding="utf-8")

    written = create_project("cabi", "demo-app", target, force=True)
    assert set(written) == {target / rel for rel in expected}
    for rel_path, content in expected.items():
        assert (target / rel_path).read_text(encoding="utf-8") == content
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_cannot_replace_directory_with_file(tmp_path):
    target = tmp_path / "demo" / "novium.json"
    target.mkdir(parents=True)
    with pytest.raises(TemplateError, match="cannot replace a directory"):
        create_project("lang", "demo", target.parent)


@pytest.mark.parametrize(
    "unsafe",
    ["../escape.txt", "sub/../../escape.txt", "/etc/escape.txt", "C:/escape.txt"],
)
def test_template_path_traversal_is_rejected(tmp_path, monkeypatch, unsafe):
    monkeypatch.setitem(
        TEMPLATES, "evil", TemplateInfo("evil", "unsafe", {unsafe: "boom"}))
    with pytest.raises(TemplateError, match="unsafe template path"):
        create_project("evil", "demo", tmp_path / "proj")
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "proj" / "escape.txt").exists()
