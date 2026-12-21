"""Pre-flight check for filming day — run this ONCE before the camera rolls.

Exercises every director's-console control end-to-end, in an isolated
NOVIUM_HOME, and prints PASS/FAIL per beat so a broken control is caught
before a take instead of during one.

    py scripts/video/smoke.py

Exit code 0 = every beat is shootable.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from nupm import troll, videomode  # noqa: E402

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def run(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "novium-upm.py"), *args],
        cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )


def output(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


def first_line(blob: str) -> str:
    lines = blob.strip().splitlines()
    return lines[0][:70] if lines else ""


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="nupm-smoke-"))
    demo = home / "demo"
    demo.mkdir()

    env = dict(os.environ)
    env["NOVIUM_HOME"] = str(home / "novium")
    env["NOVIUM_TROLL"] = "1"
    env["NOVIUM_REGISTRY"] = str(ROOT / "registry")
    env.pop("NOVIUM_JSON", None)
    env.pop("NOVIUM_AGENT", None)

    # The director's console writes video-mode.json from its own process:
    # point the parent at the same NOVIUM_HOME the camera tab will read.
    parent_home = os.environ.get("NOVIUM_HOME")
    os.environ["NOVIUM_HOME"] = env["NOVIUM_HOME"]

    print("NUPM filming pre-flight\n")

    # --- 1. video mode master switch -------------------------------------
    videomode.clear()
    check("video mode starts off", videomode.enabled() is False)
    videomode.update(enabled=True)
    check("`mode on` enables video mode", videomode.enabled() is True)

    # --- 2. queue an exact joke by text ----------------------------------
    needle = "99 little"
    index = next((i for i, j in enumerate(troll._TROLL_JOKES) if needle in j), None)
    check("joke pool has the '99 little bugs' entry", index is not None)
    if index is not None:
        videomode.update(joke_index=index)
        out = run(["joke"], demo, env).stdout.strip()
        check("`nupm joke` fires the queued joke", out == troll._TROLL_JOKES[index],
              out[:70])

    # --- 3. the real-history joke ----------------------------------------
    hist = next((i for i, j in enumerate(troll._TROLL_JOKES) if "v1.2-dev3" in j), None)
    check("real-history joke is in the pool", hist is not None)
    if hist is not None:
        videomode.update(joke_index=hist)
        out = run(["joke"], demo, env).stdout.strip()
        check("queued history joke fires verbatim", out == troll._TROLL_JOKES[hist],
              out[:70])

    # --- 4. clear the queue -> random again -------------------------------
    videomode.update(joke_index=None)
    check("`joke off` falls back to random", videomode.joke_index(len(troll._TROLL_JOKES)) is None)

    # --- 5. version on camera --------------------------------------------
    videomode.update(enabled=True, version="1.4-l2")
    out = run(["--version"], demo, env).stdout.strip()
    check("`version 1.4-l2` shows on camera", out == "nupm 1.4-l2", out)
    videomode.update(version=None)
    out = run(["--version"], demo, env).stdout.strip()
    check("version override off shows repo version", out.startswith("nupm 1.4."),
          out)

    # --- 6. demo project: manifest -> lockfile ---------------------------
    (demo / "novium.json").write_text(json.dumps({
        "name": "demo", "version": "1.0.0", "edition": "2024", "kind": "lang",
    }, indent=2) + "\n", encoding="utf-8")
    res = run(["i"], demo, env)
    lock = demo / "novium.lock.json"
    check("`nupm i` writes a lockfile", lock.is_file(),
          "" if lock.is_file() else first_line(output(res)))

    # --- 7. tamper the lockfile -> `lock verify` prints code 1-04 --------
    if lock.is_file():
        raw = lock.read_bytes()
        marker = b'"contentHash": "'
        pos = raw.find(marker) + len(marker)
        flipped = b"0" if raw[pos:pos + 1] != b"0" else b"1"
        lock.write_bytes(raw[:pos] + flipped + raw[pos + 1:])

        res = run(["lock", "verify"], demo, env)
        blob = output(res)
        check("tampered lock yields code 1-04", "1-04" in blob and res.returncode == 1,
              next((ln for ln in blob.splitlines() if "1-04" in ln), "")[:70])

        # --- 8. heal: `nupm i` rewrites the lockfile ---------------------
        res = run(["i"], demo, env)
        res = run(["lock", "verify"], demo, env)
        check("`nupm i` heals the lockfile (`lock verify` OK)",
              "lock: OK" in res.stdout, first_line(res.stdout))

        # --- 9. garbled JSON -> still 1-04, not 'no lockfile' ------------
        raw = lock.read_bytes()
        lock.write_bytes(raw[:20] + b"XXX" + raw[23:])
        res = run(["lock", "verify"], demo, env)
        blob = output(res)
        check("garbled lockfile reports corrupt + code 1-04",
              "1-04" in blob and "No lockfile found" not in blob, first_line(blob))

        # --- 10. `nupm i` recovers a garbled lockfile --------------------
        res = run(["i"], demo, env)
        res = run(["lock", "verify"], demo, env)
        check("`nupm i` recovers a garbled lockfile", "lock: OK" in res.stdout,
              first_line(res.stdout))

    # --- 11. dashboard + history + code lookup ---------------------------
    res = run(["status", "--json"], demo, env)
    try:
        json.loads(res.stdout)
        ok = True
    except ValueError:
        ok = False
    check("`nupm status --json` emits valid JSON", ok, res.stdout.strip()[:60])
    res = run(["log"], demo, env)
    check("`nupm log` has entries to show", res.returncode == 0 and bool(res.stdout.strip()),
          first_line(res.stdout))
    res = run(["code", "1-04"], demo, env)
    check("`nupm code 1-04` explains the code", res.returncode == 0 and "1-04" in res.stdout,
          first_line(res.stdout))

    if parent_home is None:
        os.environ.pop("NOVIUM_HOME", None)
    else:
        os.environ["NOVIUM_HOME"] = parent_home
    shutil.rmtree(home, ignore_errors=True)

    print()
    if FAILS:
        print(f"{len(FAILS)} beat(s) NOT shootable: {', '.join(FAILS)}")
        return 1
    print("all beats shootable — roll camera")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
