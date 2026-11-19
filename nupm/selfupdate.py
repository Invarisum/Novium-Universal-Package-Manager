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

_RELEASE_RE = re.compile(
    r"^v?\d+(?:\.\d+){0,3}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def _current_version() -> str:
    # Single source of truth: nupm.__version__ (installed metadata / pyproject).
    from . import __version__
    return __version__

def _parse_ver(v: str) -> tuple[int, ...]:
    # Only numeric release components count; digits in prerelease tags such as
    # "rc1" must not inflate the comparison tuple.
    core = re.split(r"[-+]", str(v).strip().lstrip("v"), maxsplit=1)[0]
    parts = re.findall(r"\d+", core)
    return tuple(int(p) for p in parts[:3]) or (0,)


def usable_release(version: str, meta: object) -> bool:
    """Hardened release gate: well-formed version + sha256 present."""
    if not _RELEASE_RE.match(str(version).strip()):
        return False
    if not isinstance(meta, dict):
        return False
    checksum = meta.get("sha256", "")
    return isinstance(checksum, str) and bool(checksum.strip())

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


def _release_entry(registry_url: str, version: str) -> dict:
    """Fetch the registry entry for a specific NUPM release version."""
    try:
        from .registry import PackageRegistry

        index = PackageRegistry(registry_url).load_index()
    except Exception:
        return {}
    for key in ("novium_upm", "novium-upm", "nupm"):
        versions = (index.get("packages") or {}).get(key)
        if isinstance(versions, dict) and isinstance(versions.get(version), dict):
            return versions[version]
    return {}


def _download_verified(entry: dict, destination_dir: Path) -> Path:
    """Download the advertised artifact and verify checksum + signature."""
    from .downloader import download, guess_filename
    from .guard import SecurityPolicy, load_policy
    from .signing import default_trust_store, verify_package_signature

    url = str(entry.get("url") or entry.get("source") or "")
    if not url:
        raise RuntimeError("release entry has no artifact URL")
    expected = str(entry.get("sha256", "")).strip()
    if not expected:
        raise RuntimeError("release entry has no sha256 checksum")
    destination = destination_dir / guess_filename(url)
    result = download(url, destination, expected_hash=expected, timeout=120)
    artifact = Path(result.path)
    signature = entry.get("signature")
    policy: SecurityPolicy = load_policy()
    if signature is not None or policy.require_signatures:
        if signature is None:
            raise RuntimeError("signature required by policy but release is unsigned")
        ok, reason = verify_package_signature(artifact.read_bytes(), signature,
                                              default_trust_store())
        if not ok:
            raise RuntimeError(f"release signature rejected: {reason}")
    return artifact


def _install_artifact(artifact: Path, newest: str) -> int:
    """Install a verified self-update artifact by type."""
    name = artifact.name.lower()
    suffix = ".tar.gz" if name.endswith(".tar.gz") else artifact.suffix.lower()
    if suffix == ".msi" and sys.platform == "win32":
        command = ["msiexec", "/i", str(artifact), "/qn", "/norestart"]
    elif suffix == ".exe" and sys.platform == "win32":
        command = [str(artifact), "/install", "/quiet", "/norestart"]
    elif suffix == ".whl":
        command = [sys.executable, "-m", "pip", "install", "-q",
                   "--force-reinstall", str(artifact)]
    elif suffix in (".zip", ".tar.gz", ".tgz"):
        import shutil
        import tarfile
        import tempfile
        import zipfile

        stage = Path(tempfile.mkdtemp(prefix="nupm-selfupdate-"))
        if suffix == ".zip":
            with zipfile.ZipFile(artifact) as archive:
                archive.extractall(stage)
        else:
            with tarfile.open(artifact, "r:*") as archive:
                try:
                    archive.extractall(stage, filter="data")  # Python 3.12+
                except TypeError:
                    archive.extractall(stage)
        candidates = [p for p in stage.iterdir() if p.is_dir()]
        source = candidates[0] if len(candidates) == 1 else stage
        if not (source / "pyproject.toml").is_file():
            shutil.rmtree(stage, ignore_errors=True)
            raise RuntimeError("source artifact has no pyproject.toml")
        command = [sys.executable, "-m", "pip", "install", "-q", "-e", str(source)]
    else:
        raise RuntimeError(f"unsupported self-update artifact type: {suffix or '(none)'}")
    rc = subprocess.run(command, check=False).returncode
    if rc != 0:
        print(f"nupm: self-update install failed (rc={rc})", file=sys.stderr)
    return 0 if rc == 0 else 1


def do_self_update(registry_url: str = "") -> int:
    avail, cur, newest = check_self_update(registry_url)
    if not avail:
        print(f"nupm: already latest ({cur})")
        return 0
    print(f"nupm: updating {cur} -> {newest} ...")
    try:
        from .guard import audit

        audit("selfupdate.start", current=cur, target=newest)
    except Exception:
        pass

    mgr_dir = Path(__file__).resolve().parent.parent
    entry = _release_entry(registry_url, newest)
    if entry:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="nupm-selfupdate-") as td:
            try:
                artifact = _download_verified(entry, Path(td))
            except Exception as exc:
                print(f"nupm: self-update verification failed: {exc}", file=sys.stderr)
                return 1
            try:
                rc = _install_artifact(artifact, newest)
            except Exception as exc:
                print(f"nupm: self-update install failed: {exc}", file=sys.stderr)
                return 1
            if rc == 0:
                print(f"nupm: self-update ok ({newest})")
                try:
                    from .guard import audit

                    audit("selfupdate.ok", current=cur, target=newest)
                except Exception:
                    pass
            return rc

    # No published artifact: explicit local-checkout reinstall only.
    if not _trusted_checkout(mgr_dir):
        print("nupm: self-update refused: source checkout is world-writable",
              file=sys.stderr)
        return 1
    if os.environ.get("NOVIUM_SELF_UPDATE_LOCAL", "") != "1":
        print("nupm: no verified artifact published for this version. To reinstall "
              "this source checkout explicitly, run with NOVIUM_SELF_UPDATE_LOCAL=1.",
              file=sys.stderr)
        return 1
    try:
        rc = subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                             "-e", str(mgr_dir)], check=False).returncode
        if rc == 0:
            print(f"nupm: self-update ok ({newest})")
            return 0
    except Exception:
        print("nupm: reinstall failed", file=sys.stderr)
    print("nupm: pull manager folder + `pip install -e .`")
    return 1
