"""NUPM self-update: checks registry for newer novium_upm release (v1.0 hardened).

Trust rules for a registry release entry (all must hold, else it is ignored):
- version string parses as dotted numeric (`1.2.3`, optional prerelease);
- entry is a dict and carries a non-empty `sha256` checksum;
- NOVIUM_OFFLINE=1 disables all network/registry contact.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

_RELEASE_RE = re.compile(r"^v?\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?$")


def _current_version() -> str:
    # Single source of truth: nupm.__version__ (installed metadata / pyproject).
    from . import __version__
    return __version__

def _parse_ver(v: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(v))
    return tuple(int(p) for p in parts[:3]) or (0,)


def usable_release(version: str, meta: object) -> bool:
    """Hardened release gate: well-formed version + sha256 present."""
    if not _RELEASE_RE.match(str(version).strip()):
        return False
    return isinstance(meta, dict) and bool(str(meta.get("sha256", "")).strip())

def check_self_update(registry_url: str = "") -> tuple[bool, str, str]:
    cur = _current_version()
    if os.environ.get("NOVIUM_OFFLINE", "") == "1":
        return False, cur, cur
    newest = ""
    cands: list[str] = []
    reg = registry_url or os.environ.get("NOVIUM_REGISTRY", "")
    if reg:
        cands.append(reg)
    home_reg = Path.home() / ".novium" / "local-registry" / "registry.json"
    if home_reg.is_file():
        cands.append(home_reg.as_uri())
    for cand in cands:
        try:
            from .registry import PackageRegistry
            idx = PackageRegistry(cand).load_index()
            pkgs = idx.get("packages", {})
            for key in ("novium_upm", "novium-upm", "nupm"):
                if key in pkgs and isinstance(pkgs[key], dict):
                    for ver, meta in pkgs[key].items():
                        if not usable_release(ver, meta):
                            continue  # ignore unsigned/malformed releases
                        if not newest or _parse_ver(ver) > _parse_ver(newest):
                            newest = str(ver)
        except Exception:
            continue
    if newest and _parse_ver(newest) > _parse_ver(cur):
        return True, cur, newest
    return False, cur, newest or cur

#: Self-update notices are cached so `nupm b`/`r` never pay repeated registry
#: round-trips. Explicit `nupm self-update` still performs a fresh check.
SELF_UPDATE_TTL_SECONDS = 6 * 60 * 60


def _notice_cache_path() -> Path:
    env = os.environ.get("NOVIUM_CACHE_DIR")
    root = Path(env) if env else Path.home() / ".novium"
    return root / "self-update-check.json"


def _cached_notice(key: str) -> tuple[bool, str, str] | None:
    try:
        data = json.loads(_notice_cache_path().read_text(encoding="utf-8"))
        entry = data.get(key) or {}
        if time.time() - float(entry.get("checked_at", 0)) > SELF_UPDATE_TTL_SECONDS:
            return None
        value = entry.get("result") or []
        if len(value) != 3:
            return None
        return bool(value[0]), str(value[1]), str(value[2])
    except Exception:
        return None


def _cache_notice(key: str, result: tuple[bool, str, str]) -> None:
    try:
        path = _notice_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, object] = {}
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data[key] = {"checked_at": time.time(), "result": list(result)}
        path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    except Exception:
        pass


def maybe_self_update(registry_url: str = "") -> None:
    # Quiet by default: update notices during builds/runs create noise without
    # helping. Opt in explicitly with NOVIUM_SELF_UPDATE_NOTICE=1.
    if os.environ.get("NOVIUM_NO_SELF_UPDATE", "") == "1":
        return
    if os.environ.get("NOVIUM_SELF_UPDATE_NOTICE", "") != "1":
        return
    try:
        key = registry_url or os.environ.get("NOVIUM_REGISTRY", "") or "default"
        result = _cached_notice(key)
        if result is None:
            result = check_self_update(registry_url)
            _cache_notice(key, result)
        avail, cur, newest = result
        if avail:
            print(f"nupm: self-update {cur} -> {newest} (run `nupm self-update`)")
    except Exception:
        pass

def _trusted_checkout(path: Path) -> bool:
    """Refuse to pip-install from a world-writable source tree on POSIX."""
    if os.name == "nt":
        return True
    try:
        import stat

        return not bool(path.stat().st_mode & stat.S_IWOTH)
    except OSError:
        return False


def do_self_update(registry_url: str = "") -> int:
    avail, cur, newest = check_self_update(registry_url)
    if not avail:
        print(f"nupm: already latest ({cur})")
        return 0
    mgr_dir = Path(__file__).resolve().parent.parent
    # The registry sha256 is only an availability signal: no artifact is
    # downloaded or verified here. Reinstalling the local checkout must be an
    # explicit, trusted action — never a silent consequence of `nupm self-update`.
    if not _trusted_checkout(mgr_dir):
        print("nupm: self-update refused: source checkout is world-writable",
              file=sys.stderr)
        return 1
    if os.environ.get("NOVIUM_SELF_UPDATE_LOCAL", "") != "1":
        print(f"nupm: {newest} is available, but verified artifact updates are not "
              "implemented. To reinstall this source checkout explicitly, run with "
              "NOVIUM_SELF_UPDATE_LOCAL=1.", file=sys.stderr)
        return 1
    print(f"nupm: updating {cur} -> {newest} ...")
    try:
        from .guard import audit

        audit("selfupdate", current=cur, target=newest)
    except Exception:
        pass
    try:
        rc = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", str(mgr_dir)]).returncode
        if rc == 0:
            print(f"nupm: self-update ok ({newest})")
            return 0
    except Exception:
        print("nupm: reinstall failed", file=sys.stderr)
    print("nupm: pull manager folder + `pip install -e .`")
    return 1
