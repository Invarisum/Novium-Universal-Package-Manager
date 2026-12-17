"""Structured error codes (``X-XX``): catalog integrity, CLI surfacing."""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest import mock

from nupm import errors
from nupm.cli import _error_code, _json_error
from nupm.errors import CATEGORIES, DOCS_BASE, ERRORS
from nupm.ux import error as ux_error

ROOT = Path(__file__).resolve().parent.parent
CODE_RE = re.compile(r"^[0-5]-\d{2}$")


class TestCatalog:
    def test_every_code_matches_xzxx_shape_and_is_unique(self):
        codes = list(ERRORS)
        assert len(codes) == len(set(codes))
        for code in codes:
            assert CODE_RE.match(code), code

    def test_all_five_categories_present(self):
        seen = {int(code.split("-", 1)[0]) for code in ERRORS}
        assert seen == set(CATEGORIES)

    def test_titles_inspections_and_fixes_are_nonempty(self):
        for title, inspection, fix in ERRORS.values():
            assert title and inspection and fix

    def test_is_valid_accepts_known_and_rejects_unknown(self):
        assert errors.is_valid("2-04") is True
        assert errors.is_valid("9-99") is False
        assert errors.is_valid("") is False
        assert errors.is_valid("2-4") is False
        assert errors.is_valid("x-01") is False

    def test_doc_link_uses_repo_catalog(self):
        assert errors.doc_link("2-04") == f"{DOCS_BASE}#2-04"

    def test_describe_returns_machine_payload(self):
        payload = errors.describe("3-04")
        assert payload["code"] == "3-04"
        assert payload["category"] == 3
        assert payload["title"] == "timeout"
        assert payload["link"].endswith("#3-04")
        assert errors.describe("9-99")["category"] is None


class TestFormatError:
    def test_block_contains_code_inspection_fix_and_link(self):
        block = errors.format_error("2-04", "hash differs for math-1.0.zip")
        assert "code 2-04: checksum mismatch" in block
        assert "detail:     hash differs for math-1.0.zip" in block
        assert "inspection: downloaded artifact hash does not match" in block
        assert "fix route:  nupm i --reinstall <pkg>" in block
        assert f"reference:  {DOCS_BASE}#2-04" in block

    def test_block_without_detail_has_no_detail_line(self):
        block = errors.format_error("1-03")
        assert "detail:" not in block
        assert block.splitlines()[0] == "code 1-03: lockfile missing"

    def test_unknown_code_falls_back_gracefully(self):
        block = errors.format_error("9-99")
        assert "unknown code" in block
        assert DOCS_BASE in block

    def test_success_codes_are_not_errors(self):
        for code in ("0-01", "0-04", "0-05"):
            assert errors.is_valid(code)
            title, _inspection, _fix = errors.ERRORS[code]
            assert int(code.split("-", 1)[0]) == 0
            assert errors.describe(code)["category"] == 0
            assert "fail" not in title.lower()


class TestCodedError:
    def test_carries_code_and_detail(self):
        err = errors.fail("2-02", "no entry for ghost")
        assert err.code == "2-02"
        assert "ghost" in str(err)

    def test_detail_defaults_to_title(self):
        err = errors.CodedError("1-03")
        assert str(err) == "lockfile missing"


def test_ux_error_without_code_prints_single_line(capsys):
    plain = ux_error("boom")
    err = capsys.readouterr().err
    assert plain == "nupm: error: boom"
    assert "error 1-" not in err
    assert "nupm: error: boom" in err


def test_ux_error_with_code_prints_block(capsys):
    ux_error("download failed", code="3-01")
    err = capsys.readouterr().err
    assert "nupm: error: download failed" in err
    assert "code 3-01: network unreachable" in err
    assert "inspection: DNS resolution or the TCP connection" in err
    assert f"{DOCS_BASE}#3-01" in err


class TestCliExceptionMapping:
    def test_mapped_exception_returns_code(self):
        from nupm.manifest import ManifestError

        assert _error_code(ManifestError("bad manifest")) == "1-02"

    def test_subclass_inherits_code_via_mro(self):
        from nupm.manifest import ManifestError

        class WeirdManifestError(ManifestError):
            pass

        assert _error_code(WeirdManifestError("odd")) == "1-02"

    def test_coded_error_uses_own_code_attribute(self):
        err = errors.fail("4-02", "suite failed")
        assert getattr(err, "code", "") == "4-02"

    def test_unmapped_exception_returns_empty(self):
        assert _error_code(RuntimeError("mystery")) == ""

    def test_json_error_includes_code_when_given(self, capsys):
        _json_error("failed", exit_code=1, code="2-04")
        payload = json.loads(capsys.readouterr().err)
        assert payload["code"] == "2-04"
        assert payload["exit_code"] == 1

    def test_json_error_omits_code_when_absent(self, capsys):
        _json_error("failed", exit_code=1)
        payload = json.loads(capsys.readouterr().err)
        assert "code" not in payload


def test_main_surfaces_code_for_typed_exception(tmp_path, monkeypatch,
                                                capsys):
    """End-to-end: a command raising a mapped exception prints the block."""
    from nupm import cli, commands
    from nupm.manifest import ManifestError

    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    with mock.patch.object(commands, "cmd_list",
                           side_effect=ManifestError("schema mismatch")):
        rc = cli.main(["list"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "code 1-02" in err
    assert f"{DOCS_BASE}#1-02" in err


def test_main_surfaces_code_for_coded_exception(tmp_path, monkeypatch,
                                                capsys):
    """CodedError raised anywhere carries its own code through main."""
    from nupm import cli, commands

    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    with mock.patch.object(commands, "cmd_list",
                           side_effect=errors.fail("2-02", "ghost")):
        rc = cli.main(["list"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "code 2-02: package not found" in err
    assert "ghost" in err
    assert f"{DOCS_BASE}#2-02" in err


def test_main_json_error_includes_code(tmp_path, monkeypatch, capsys):
    from nupm import cli, commands

    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    monkeypatch.setattr("nupm.ux.flag",
                        lambda name, **_k: name in ("json", "quiet"))
    with mock.patch.object(commands, "cmd_list",
                           side_effect=errors.fail("2-02", "ghost")):
        rc = cli.main(["--json", "list"])
    assert rc == 1
    payload = json.loads(capsys.readouterr().err)
    assert payload["code"] == "2-02"


def test_docs_catalog_is_in_sync_with_registry():
    doc = (ROOT / "docs" / "error_codes.md").read_text(encoding="utf-8")
    headings = set(re.findall(r"(?m)^## (\d-\d\d)$", doc))
    assert headings == set(ERRORS)
    # Quick index covers every code too.
    index = set(re.findall(r"`(\d-\d\d)`\]", doc))
    assert index == set(ERRORS)
    for code in ERRORS:
        assert f"[Permalink]({DOCS_BASE}#{code})" in doc
