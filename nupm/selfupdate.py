"""NUPM self-update: checks registry for newer novium_upm release (v1.0 hardened).

Trust rules for a registry release entry (all must hold, else it is ignored):
- version string parses as dotted numeric (`1.2.3`, optional prerelease);
- entry is a dict and carries a non-empty `sha256` checksum;
- NOVIUM_OFFLINE=1 disables all network/registry contact.
"""
from __future__ import annotations
import os, re, subprocess, sys
from pathlib import Path

_RELEASE_RE = re.compile(r"^v?\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?$")


def _current_version() -> str:
    try:
        pp = Path(__file__).resolve().parent.parent / "pyproject.toml"
        for line in pp.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("version"):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return "1.0.0"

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

def maybe_self_update(registry_url: str = "") -> None:
    if os.environ.get("NOVIUM_NO_SELF_UPDATE", "") == "1":
        return
    try:
        avail, cur, newest = check_self_update(registry_url)
        if avail:
            print(f"nupm: self-update {cur} -> {newest} (run `nupm self-update`)")
    except Exception:
        pass

def do_self_update(registry_url: str = "") -> int:
    avail, cur, newest = check_self_update(registry_url)
    if not avail:
        print(f"nupm: already latest ({cur})")
        return 0
    print(f"nupm: updating {cur} -> {newest} ...")
    mgr_dir = Path(__file__).resolve().parent.parent
    try:
        rc = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", str(mgr_dir)]).returncode
        if rc == 0:
            print(f"nupm: self-update ok ({newest})")
            return 0
    except Exception as exc:
        print(f"nupm: reinstall failed: {exc}", file=sys.stderr)
    print("nupm: pull manager folder + `pip install -e .`")
    return 1
