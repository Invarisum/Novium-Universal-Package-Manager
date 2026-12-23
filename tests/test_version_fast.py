"""v1.4: source-checkout version lookup avoids importlib.metadata on startup."""
from __future__ import annotations

import contextlib
import importlib
import re
from pathlib import Path
from unittest import mock

import nupm


def _pyproject_version() -> str:
    text = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    raw = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text).group(1)  # type: ignore[union-attr]
    return raw.replace("+l", "-l", 1)


def test_source_version_reads_pyproject():
    assert nupm._source_version() == _pyproject_version()
    assert nupm.__version__ == _pyproject_version()


def test_source_version_missing_file_returns_empty(tmp_path):
    fake = tmp_path / "nupm" / "__init__.py"
    with mock.patch.object(nupm, "__file__", str(fake)):
        assert nupm._source_version() == ""


def test_source_version_loop_edges():
    with mock.patch("builtins.open", mock.mock_open(read_data='version = ""\nname = x\n')):
        assert nupm._source_version() == ""
    with mock.patch("builtins.open", mock.mock_open(read_data="name = x\n")):
        assert nupm._source_version() == ""


def test_lazy_exports_and_dir():
    import nupm.lockfile

    assert nupm.Lockfile is nupm.lockfile.Lockfile
    assert "Lockfile" in dir(nupm)
    with mock.patch.object(nupm, "_LAZY", {}), contextlib.suppress(AttributeError):
        _ = nupm.NotARealName


def test_metadata_fallback_when_no_local_version(tmp_path):
    from importlib.metadata import PackageNotFoundError

    fake = tmp_path / "nupm" / "__init__.py"
    with (mock.patch.object(nupm, "__file__", str(fake)),
          mock.patch("importlib.metadata.version",
                     side_effect=PackageNotFoundError)):
        importlib.reload(nupm)
        assert nupm.__version__ == nupm._FALLBACK_VERSION
    importlib.reload(nupm)


def test_metadata_version_is_normalized_for_display(tmp_path):
    fake = tmp_path / "nupm" / "__init__.py"
    with (mock.patch.object(nupm, "__file__", str(fake)),
          mock.patch("importlib.metadata.version", return_value="1.4+l2")):
        importlib.reload(nupm)
        assert nupm.__version__ == "1.4-l2"
    importlib.reload(nupm)
