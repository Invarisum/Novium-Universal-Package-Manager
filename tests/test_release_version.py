"""Release tag validation is PEP 440 aware and shell independent."""
from __future__ import annotations

import io
from contextlib import redirect_stderr, redirect_stdout

import pytest

from scripts import check_release_version as crv


def test_canonical_forms():
    assert crv.canonical("v1.4-rc2") == "1.4.0rc2"
    assert crv.canonical("1.4.0rc2") == "1.4.0rc2"
    assert crv.canonical("v1.3") == "1.3.0"
    assert crv.canonical("2.0.1") == "2.0.1"
    assert crv.canonical("v1.4-dev3") == "1.4.0dev3"
    assert crv.canonical("1.4.0.dev3") == "1.4.0dev3"
    assert crv.canonical("v1.4-l2") == "1.4-l2"
    assert crv.canonical("1.4-l2") == "1.4-l2"
    assert crv.canonical("1.4+l2") == "1.4-l2"


def test_canonical_rejects_garbage():
    with pytest.raises(ValueError):
        crv.canonical("not-a-version")


def test_main_accepts_matching_tag():
    with redirect_stdout(io.StringIO()):
        assert crv.main(["v1.4-rc2", "1.4.0rc2"]) == 0


def test_main_writes_github_output(tmp_path, monkeypatch):
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    with redirect_stdout(io.StringIO()):
        assert crv.main(["v1.4-rc2", "1.4.0rc2"]) == 0
    content = out.read_text(encoding="utf-8")
    assert "tag=v1.4-rc2" in content
    assert "version=1.4.0rc2" in content


def test_main_rejects_unparseable_tag():
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert crv.main(["not-a-version", "1.4.0rc11"]) == 2


def test_main_rejects_mismatch():
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert crv.main(["v1.5-rc2", "1.4.0rc2"]) == 1
