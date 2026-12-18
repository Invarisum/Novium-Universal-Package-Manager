"""`nupm log` / `nupm restore` (per-file history) + search category filters."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from nupm import filelog
from nupm.cli import build_parser
from nupm.commands import SEARCH_FILTERS, _matches_filters


@pytest.fixture(autouse=True)
def _isolated_history(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("NOVIUM_HISTORY", raising=False)


def _run(argv):
    args = build_parser().parse_args(argv)
    from nupm import commands

    commands._ensure_handler_globals(args.func)
    import contextlib
    import io

    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = args.func(args)
    return rc, buf.getvalue(), err.getvalue()


def _parse_json(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        idx = text.find("\n{")
        return json.loads(text[idx + 1:])


# ---------------------------------------------------------------- filelog -- #

def test_snapshot_records_and_prunes(tmp_path):
    f = tmp_path / "novium.json"
    for i in range(30):
        f.write_text(f"v{i}", encoding="utf-8")
        filelog.snapshot(f, command=f"step{i}")
    entries = filelog.entries_for(f)
    assert filelog.KEEP_PER_FILE >= len(entries) > 0
    assert entries[0]["command"].startswith("step")  # newest first
    # Oldest blobs pruned; every remaining entry is readable.
    for e in entries:
        data = filelog.read_snapshot(e)
        assert data is not None
        assert data.decode("utf-8").startswith("v")


def test_snapshot_tombstone_for_missing_file(tmp_path):
    f = tmp_path / "gone.json"
    entry = filelog.snapshot(f, command="clean")
    assert entry["deleted"] is True
    assert filelog.read_snapshot(entry) is None


def test_snapshot_disabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HISTORY", "0")
    f = tmp_path / "x.json"
    f.write_text("data", encoding="utf-8")
    assert filelog.snapshot(f, command="t") is None
    assert filelog.entries_for(f) == []


def test_restore_previous_content_and_undo(tmp_path):
    f = tmp_path / "novium.json"
    f.write_text("original", encoding="utf-8")
    filelog.snapshot(f, command="before")
    f.write_text("mutated", encoding="utf-8")  # not yet snapshotted

    rc, out, _ = _run(["restore", str(f)])
    assert rc == 0
    assert f.read_text(encoding="utf-8") == "original"
    assert "Undo this restore" in out
    # The pre-restore content ("mutated") was snapshotted automatically,
    # so a bare second restore undoes the restore.
    rc, out, _ = _run(["restore", str(f)])
    assert rc == 0
    assert f.read_text(encoding="utf-8") == "mutated"


def test_restore_to_older_offset(tmp_path):
    f = tmp_path / "novium.lock.json"
    for v in ("v1", "v2", "v3"):
        f.write_text(v, encoding="utf-8")
        filelog.snapshot(f, command=v)
    # Newest-first: [v3, v2, v1]. --to 2 restores the third-newest (v1).
    rc, out, _ = _run(["restore", str(f), "--to", "2"])
    assert rc == 0
    assert f.read_text(encoding="utf-8") == "v1"


def test_restore_deleted_file(tmp_path):
    f = tmp_path / "novium.lock.json"
    f.write_text("keepme", encoding="utf-8")
    filelog.snapshot(f, command="before-clean")
    f.unlink()  # e.g. nupm clean removed it
    rc, out, _ = _run(["restore", str(f)])
    assert rc == 0
    assert f.read_text(encoding="utf-8") == "keepme"


def test_restore_tombstone_removes_current(tmp_path):
    f = tmp_path / "novium.json"
    filelog.snapshot(f, command="clean")  # tombstone: absent
    f.write_text("unwanted", encoding="utf-8")
    rc, out, _ = _run(["restore", str(f)])
    assert rc == 0
    assert not f.exists()


def test_restore_out_of_range_and_no_history(tmp_path):
    f = tmp_path / "none.json"
    rc, out, err = _run(["restore", str(f)])
    assert rc == 1
    assert "No history" in err
    f2 = tmp_path / "one.json"
    f2.write_text("a", encoding="utf-8")
    filelog.snapshot(f2, command="only")
    rc, out, err = _run(["restore", str(f2), "--to", "5"])
    assert rc == 1
    assert "only 1 snapshot(s)" in err


def test_restore_json(tmp_path):
    f = tmp_path / "novium.json"
    f.write_text("data", encoding="utf-8")
    filelog.snapshot(f, command="pre")
    f.write_text("changed", encoding="utf-8")
    rc, out, _ = _run(["restore", str(f), "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["restored"] is True
    assert payload["file"].endswith("novium.json")


def test_log_lists_history_and_global_tail(tmp_path):
    f1 = tmp_path / "novium.json"
    f2 = tmp_path / "novium.lock.json"
    f1.write_text("a", encoding="utf-8")
    filelog.snapshot(f1, command="manifest.save")
    f2.write_text("b", encoding="utf-8")
    filelog.snapshot(f2, command="lockfile.save")
    rc, out, _ = _run(["log", str(f1)])
    assert rc == 0
    assert "History for" in out and "manifest.save" in out
    rc, out, _ = _run(["log"])
    assert rc == 0
    assert "lockfile.save" in out and "manifest.save" in out
    rc, out, _ = _run(["log", "--json"])
    payload = _parse_json(out)
    assert payload["count"] == 2


def test_log_no_history_message(tmp_path):
    rc, out, _ = _run(["log", str(tmp_path / "nothing.json")])
    assert rc == 0
    assert "No history" in out


def test_log_global_empty_index(tmp_path):
    """`nupm log` with a pristine history store shows the hint."""
    rc, out, _ = _run(["log"])
    assert rc == 0
    assert "No history yet" in out


def test_restore_requires_file_argument():
    rc, out, err = _run(["restore"])
    assert rc == 2
    assert "a file path is required" in err


def test_restore_text_mode_error_path(tmp_path, monkeypatch):
    f = tmp_path / "novium.json"
    f.write_text("data", encoding="utf-8")
    filelog.snapshot(f, command="pre")
    f.write_text("changed", encoding="utf-8")
    monkeypatch.setattr(filelog, "restore",
                        lambda *a, **k: {"restored": False,
                                         "error": "disk on fire"})
    rc, out, err = _run(["restore", str(f)])
    assert rc == 1
    assert "disk on fire" in err


# ---------------------------------------------------- filelog unit edges -- #

def test_read_jsonl_skips_blank_and_corrupt_lines(tmp_path):
    f = tmp_path / "novium.json"
    f.write_text("data", encoding="utf-8")
    filelog.snapshot(f, command="ok")
    meta = filelog._file_dir(f) / "meta.jsonl"
    text = meta.read_text(encoding="utf-8")
    meta.write_text("\n{corrupt\n" + text, encoding="utf-8")
    entries = filelog.entries_for(f)
    assert entries and entries[0]["command"] == "ok"


def test_read_jsonl_swallows_oserror(tmp_path, monkeypatch):
    f = tmp_path / "novium.json"
    f.write_text("data", encoding="utf-8")
    filelog.snapshot(f, command="ok")

    def boom(self, *a, **k):
        raise OSError("unreadable")

    monkeypatch.setattr("pathlib.Path.read_text", boom)
    assert filelog.entries_for(f) == []
    assert filelog.recent(5) == []


def test_read_snapshot_missing_blob_returns_none(tmp_path):
    f = tmp_path / "novium.json"
    f.write_text("data", encoding="utf-8")
    entry = filelog.snapshot(f, command="ok")
    blob = filelog._file_dir(f) / f"{entry['seq']:04d}.json.gz"
    blob.unlink()
    assert filelog.read_snapshot(entry) is None


def test_restore_offset_guard_and_unlink_failure(tmp_path, monkeypatch):
    f = tmp_path / "novium.json"
    f.write_text("a", encoding="utf-8")
    filelog.snapshot(f, command="only")
    assert filelog.restore(f, offset=99)["restored"] is False
    # Tombstone restore whose unlink fails surfaces the OSError.
    f2 = tmp_path / "gone.json"
    tomb = filelog.snapshot(f2, command="clean")  # absent -> tombstone
    assert tomb["deleted"] is True
    monkeypatch.setattr(Path, "unlink",
                        lambda self, *a, **k: (_ for _ in ()).throw(
                            OSError("locked")))
    result = filelog.restore(f2, offset=0)
    assert result["restored"] is False
    monkeypatch.undo()


def test_harden_registry_allowlist_allows_empty(monkeypatch, tmp_path):
    """The `if reg:` false arc: no registry configured at all."""
    from nupm.harden import harden_project

    monkeypatch.delenv("NOVIUM_REGISTRY", raising=False)
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024",
         "kind": "lang"}), encoding="utf-8")
    rep = harden_project(tmp_path, registry_url="", workspace_audit=False)
    assert all("registry" not in str(getattr(f, "title", f)).lower()
               for f in rep.findings) if rep.findings else True


# ----------------------------------------------------- integration hooks -- #

def test_lockfile_save_is_snapshotted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from nupm.lockfile import Lockfile

    lock = Lockfile()
    lock.save(tmp_path)  # first write
    (tmp_path / "novium.lock.json").write_text("mutated", encoding="utf-8")
    lock.save(tmp_path)  # second write snapshots the mutation
    rc, out, _ = _run(["restore", str(tmp_path / "novium.lock.json")])
    assert rc == 0
    assert (tmp_path / "novium.lock.json").read_text(
        encoding="utf-8") == "mutated"


def test_manifest_save_is_snapshotted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from nupm.manifest import NoviumManifest

    m = NoviumManifest(name="app", version="1.0.0")
    m.save(tmp_path)
    m.version = "2.0.0"
    m.save(tmp_path)
    rc, out, _ = _run(["restore", str(tmp_path / "novium.json")])
    assert rc == 0
    assert '"version": "1.0.0"' in (tmp_path / "novium.json").read_text(
        encoding="utf-8")


def test_clean_snapshots_files_it_deletes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pkg_meta = (tmp_path / ".novium" / "packages" / "lang" / "math"
                / "1.0.0" / ".novium-package.json")
    pkg_meta.parent.mkdir(parents=True)
    pkg_meta.write_text("{}", encoding="utf-8")
    rc, out, _ = _run(["clean"])
    assert rc == 0
    assert not pkg_meta.exists()
    rc, out, _ = _run(["restore", str(pkg_meta)])
    assert rc == 0
    assert pkg_meta.exists()


# ------------------------------------------------------------ search filters -- #

def _entry(name, description="", tags=None):
    return {"name": name, "description": description, "tags": tags or []}


def test_search_filter_keyword_sets_exist():
    for flag in ("browser", "lang", "editor", "media", "dev", "runtime",
                 "terminal"):
        assert SEARCH_FILTERS.get(flag)


def test_matches_filters_or_within_and_across():
    chrome = _entry("Google.Chrome", "Google Chrome browser")
    python = _entry("Python.Python.3.13", "Python programming language")
    assert _matches_filters(chrome, ["browser"])
    assert not _matches_filters(chrome, ["lang"])
    assert not _matches_filters(chrome, ["browser", "lang"])  # AND across
    assert _matches_filters(python, ["lang"])


def test_search_cli_filters(tmp_path, monkeypatch):
    # The conftest hermetic fixture sets $NOVIUM_REGISTRY; remove it so the
    # patched hosted-default URL is what cmd_search consults.
    monkeypatch.delenv("NOVIUM_REGISTRY", raising=False)
    url = _registry(tmp_path, {
        "Google.Chrome": _meta("Google.Chrome", "Google Chrome web browser"),
        "Python.Python.3.13": _meta("Python.Python.3.13",
                                    "Python programming language"),
        "Git.Git": _meta("Git.Git", "Git version control"),
        "VideoLAN.VLC": _meta("VideoLAN.VLC", "VLC media player"),
    })
    monkeypatch.setattr("nupm.registry.DEFAULT_REGISTRY_URL", url)

    rc, out, _ = _run(["search", "--browser"])
    assert "Google.Chrome" in out and "Python.Python.3.13" not in out
    rc, out, _ = _run(["search", "--lang"])
    assert "Python.Python.3.13" in out and "VideoLAN.VLC" not in out
    rc, out, _ = _run(["search", "--media"])
    assert "VideoLAN.VLC" in out and "Git.Git" not in out
    rc, out, _ = _run(["search", "--dev"])
    assert "Git.Git" in out and "Google.Chrome" not in out
    rc, out, _ = _run(["search", "--browser", "--lang"])  # AND across flags
    assert "package(s) found." not in out or "0 package(s) found." in out
    rc, out, _ = _run(["search", "--lang", "--json"])
    payload = _parse_json(out)
    assert {r["name"] for r in payload["results"]} == {"Python.Python.3.13"}


def _registry(tmp_path, entries):
    index = {"name": "t", "registry_version": "1.0", "packages": entries}
    (tmp_path / "registry.json").write_text(json.dumps(index),
                                            encoding="utf-8")
    return str(tmp_path)


def _meta(name, description):
    return {"1.0": {"name": name, "kind": "winget", "version": "1.0",
                    "description": description,
                    "url": f"https://dl.example/{name}",
                    "sha256": "a" * 64, "options": {}}}
