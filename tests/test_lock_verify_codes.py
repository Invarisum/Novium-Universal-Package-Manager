"""Lockfile integrity error-code surfacing: `nupm lock verify` -> 1-04."""
from __future__ import annotations

import argparse

from nupm import commands


def _ns(path, action="verify"):
    return argparse.Namespace(path=str(path), action=action)


def test_corrupt_lockfile_json_prints_1_04(tmp_path, capsys):
    (tmp_path / "novium.lock.json").write_text("{not json", encoding="utf-8")
    rc = commands.cmd_lock(_ns(tmp_path))
    out = capsys.readouterr()
    assert rc == 1
    assert "could not be parsed" in out.err
    assert "code 1-04" in out.err and "nupm i --reinstall" in out.err


def test_missing_lockfile_still_says_no_lockfile(tmp_path, capsys):
    rc = commands.cmd_lock(_ns(tmp_path))
    out = capsys.readouterr()
    assert rc == 1
    assert "No lockfile found" in out.err
    assert "1-04" not in out.err


def test_leading_bom_is_tolerated_in_manifest_and_lockfile(tmp_path):
    import json

    from nupm.lockfile import Lockfile
    from nupm.manifest import NoviumManifest

    (tmp_path / "novium.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps({
            "name": "demo", "version": "1.0.0", "edition": "2024", "kind": "lang",
        }).encode("utf-8"))
    assert NoviumManifest.load(tmp_path).name == "demo"

    lock = Lockfile(packages={})
    path = lock.save(tmp_path)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    loaded = Lockfile.load(tmp_path)
    assert loaded is not None
    assert loaded.packages == {}


def test_tampered_content_hash_verify_prints_1_04(tmp_path, capsys):
    # Generate a genuine lockfile, then flip one hex digit of contentHash.
    import json

    from nupm.lockfile import Lockfile

    lock = Lockfile(packages={})
    path = lock.save(tmp_path)
    raw = path.read_bytes()
    marker = b'"contentHash": "'
    pos = raw.find(marker) + len(marker)
    flipped = b"0" if raw[pos:pos + 1] != b"0" else b"1"
    path.write_bytes(raw[:pos] + flipped + raw[pos + 1:])

    rc = commands.cmd_lock(_ns(tmp_path))
    out = capsys.readouterr()
    assert rc == 1
    assert "contentHash: mismatch" in out.out
    assert "code 1-04" in out.out
    assert json.loads(raw)["contentHash"]  # lockfile was valid JSON before tamper
