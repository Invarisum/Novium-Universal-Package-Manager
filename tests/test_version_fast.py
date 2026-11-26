"""v1.4: source-checkout version lookup avoids importlib.metadata on startup."""
from __future__ import annotations

import importlib
from unittest import mock

import nupm


def test_source_version_reads_pyproject():
    assert nupm._source_version() == "1.4.0.dev3"
    assert nupm.__version__ == "1.4.0.dev3"


def test_source_version_missing_file_returns_empty(tmp_path):
    fake = tmp_path / "nupm" / "__init__.py"
    with mock.patch.object(nupm, "__file__", str(fake)):
        assert nupm._source_version() == ""


def test_metadata_fallback_when_no_local_version(tmp_path):
    from importlib.metadata import PackageNotFoundError

    fake = tmp_path / "nupm" / "__init__.py"
    with (mock.patch.object(nupm, "__file__", str(fake)),
          mock.patch("importlib.metadata.version",
                     side_effect=PackageNotFoundError)):
        importlib.reload(nupm)
        assert nupm.__version__ == "1.4.0.dev3"
    importlib.reload(nupm)
