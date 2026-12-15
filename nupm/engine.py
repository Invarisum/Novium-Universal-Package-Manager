"""NUPM's own software install engine (stdlib only).

Downloads vendor release archives directly, verifies them, extracts them into
a private tool store, and writes shims on PATH. No winget, apt, pip, brew or
other package manager is involved.

Layout::

    <tools root>/<tool>/<version>/   extracted payload
    <tools root>/installed.json     installed versions + exe paths
    <bin dir>/<name>.cmd|.ps1|shim   launchers
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from .security import safe_join

MANIFEST = "installed.json"
WINDOWS = sys.platform.startswith("win")


def _platform() -> str:
    return "windows" if sys.platform.startswith("win") else ("darwin" if sys.platform == "darwin" else "linux")


def _arch() -> str:
    if hasattr(os, "uname"):
        machine = os.uname().machine.lower()
    else:
        # Windows: PROCESSOR_ARCHITEW6432 reports the *native* arch when an
        # x86/x64 Python runs emulated on ARM64 (PROCESSOR_ARCHITECTURE
        # alone would claim x86 and pick wrong-arch downloads).
        machine = (os.environ.get("PROCESSOR_ARCHITEW6432")
                   or os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64")).lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(machine, machine)


def tools_root() -> Path:
    override = os.environ.get("NOVIUM_TOOLS_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return base / "Novium" / "tools"
    return Path(os.environ.get("NOVIUM_HOME", str(Path.home() / ".novium"))).expanduser() / "tools"


def bin_dir(scope: str = "user") -> Path:
    if WINDOWS:
        if scope == "global":
            return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Novium" / "bin"
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Novium" / "bin"
    return Path("/usr/local/bin") if scope == "global" else Path.home() / ".local" / "bin"


@dataclass(frozen=True)
class Recipe:
    key: str
    label: str
    url: str                       # {version}, {os}, {arch}, {ext} placeholders
    archive: str                   # zip | tar.gz
    executables: tuple[str, ...]   # file names to find after extraction
    default_version: str
    homepage: str = ""


RECIPES: dict[str, Recipe] = {
    "python": Recipe(
        "python", "Python",
        "https://www.python.org/ftp/python/{version}/python-{version}-embed-{arch}.zip",
        "zip", ("python.exe", "python3", "python"), "3.13.17",
        "https://www.python.org/",
    ),
    "uv": Recipe(
        "uv", "uv",
        "https://github.com/astral-sh/uv/releases/download/{version}/"
        "uv-{arch}-{target}.{ext}",
        "zip", ("uv.exe", "uv"), "0.5.0", "https://github.com/astral-sh/uv",
    ),
    "cmake": Recipe(
        "cmake", "CMake",
        "https://github.com/Kitware/CMake/releases/download/v{version}/"
        "cmake-{version}-{platform}-{arch}.{ext}",
        "zip", ("cmake.exe", "cmake"), "3.30.0", "https://cmake.org/",
    ),
    "ninja": Recipe(
        "ninja", "Ninja",
        "https://github.com/ninja-build/ninja/releases/download/v{version}/"
        "ninja-{target}.{ext}",
        "zip", ("ninja.exe", "ninja"), "1.12.1", "https://ninja-build.org/",
    ),
    "node": Recipe(
        "node", "Node.js",
        "https://nodejs.org/dist/v{version}/node-v{version}-{platform}-{arch}.{ext}",
        "zip", ("node.exe", "node"), "22.5.1", "https://nodejs.org/",
    ),
    "go": Recipe(
        "go", "Go",
        "https://go.dev/dl/go{version}.{platform}-{arch}.{ext}",
        "zip", ("go.exe", "go"), "1.23.0", "https://go.dev/",
    ),
}


def _target(recipe: Recipe, version: str) -> str:
    if recipe.key == "uv":
        return "pc-windows-msvc" if WINDOWS else ("apple-darwin" if _platform() == "darwin" else "unknown-linux-gnu")
    if recipe.key == "ninja":
        return "win" if WINDOWS else ("mac" if _platform() == "darwin" else "linux")
    return ""


def archive_url(recipe: Recipe, version: str) -> str:
    ext = "zip" if recipe.archive == "zip" else "tar.gz"
    platform_name = _platform()
    arch = _arch()
    if recipe.key == "cmake":
        platform_name = "windows" if WINDOWS else ("macos-universal" if _platform() == "darwin" else "linux")
        arch = "x86_64" if arch == "x86_64" else arch
    if recipe.key == "node" and arch == "arm64":
        arch = "arm64"
    if recipe.key == "python":
        # python.org embeddable archives use amd64/arm64/win32, never x86_64.
        arch = {"x86_64": "amd64", "arm64": "arm64",
                "i686": "win32"}.get(arch, arch)
    if recipe.key == "uv":
        # uv assets use aarch64 (never arm64) for ARM builds on every OS.
        arch = {"arm64": "aarch64"}.get(arch, arch)
    return recipe.url.format(
        version=version, os=platform_name, platform=platform_name,
        arch=arch, ext=ext, target=_target(recipe, version),
    )


# ---------------------------------------------------------------------------
# Download / extract
# ---------------------------------------------------------------------------

def _ssl_failures(exc: Exception) -> bool:
    text = str(exc).lower()
    return "certificate_verify_failed" in text or "certificate verify failed" in text \
        or "unable to get local issuer" in text or "cafile" in text


def _curl_download(url: str, target: Path, timeout: float) -> bool:
    """Windows 10+ ships curl.exe using the OS certificate store."""
    if not WINDOWS or not shutil.which("curl"):
        return False
    try:
        result = subprocess.run(
            ["curl", "-fL", "--max-time", str(int(timeout)), "-o", str(target), url],
            capture_output=True, text=True, check=False, timeout=timeout + 10,
        )
        return result.returncode == 0 and target.is_file() and target.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        return False


def _powershell_download(url: str, target: Path, timeout: float) -> bool:
    """Fallback using Windows PowerShell's Invoke-WebRequest (OS cert store)."""
    if not WINDOWS:
        return False
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return False
    command = (f"Invoke-WebRequest -Uri '{url}' -OutFile '{target}' "
               f"-TimeoutSec {int(timeout)} -UseBasicParsing")
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-Command", command],
            capture_output=True, text=True, check=False, timeout=timeout + 30,
        )
        return result.returncode == 0 and target.is_file() and target.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        return False


def download(url: str, destination: Path, *, sha256: str = "",
             timeout: float = 180.0, retries: int = 2,
              progress: Any = None) -> Path:
    """Download ``url`` to ``destination`` atomically, optionally verifying SHA-256.

    On Windows, a certificate-chain failure retries with the OS-provided
    curl.exe or PowerShell Invoke-WebRequest (both use the system certificate
    store, including corporate proxies). If those fail, an interactive user is
    asked before retrying unverified; ``NOVIUM_INSECURE_DOWNLOAD=1`` skips the
    prompt. All unverified retries print a warning on stderr.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    insecure = os.environ.get("NOVIUM_INSECURE_DOWNLOAD", "").strip().lower() \
        in ("1", "true", "yes", "on")
    for attempt in range(retries + 1):
        partial = destination.with_name(destination.name + ".part")
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "nupm-installer"})

            def fetch(req: Any = request, allow_insecure: bool = insecure) -> Any:
                if allow_insecure:
                    import ssl

                    opener = urllib.request.build_opener(
                        urllib.request.HTTPSHandler(
                            context=ssl._create_unverified_context()))
                    print("nupm: warning: TLS verification disabled by "
                          "NOVIUM_INSECURE_DOWNLOAD", file=sys.stderr)
                    return opener.open(req, timeout=timeout)
                return urllib.request.urlopen(req, timeout=timeout)

            with fetch() as response, partial.open("wb") as out:
                headers = getattr(response, "headers", None) or {}
                declared = headers.get("Content-Length")
                total = int(declared) if declared and declared.isdigit() else None
                done = 0
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
            if sha256:
                digest = hashlib.sha256(partial.read_bytes()).hexdigest()
                if digest.lower() != sha256.lower():
                    raise ValueError(f"checksum mismatch: expected {sha256}, got {digest}")
            partial.replace(destination)
            return destination
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_error = exc
            partial.unlink(missing_ok=True)
            if _ssl_failures(exc):
                native = (_curl_download(url, partial, timeout)
                          or _powershell_download(url, partial, timeout))
                if native:
                    if sha256:
                        digest = hashlib.sha256(partial.read_bytes()).hexdigest()
                        if digest.lower() != sha256.lower():
                            partial.unlink(missing_ok=True)
                            raise ValueError(
                                f"checksum mismatch: expected {sha256}, got {digest}") from exc
                    partial.replace(destination)
                    return destination
                if not insecure and sys.stdin.isatty():
                    try:
                        answer = input(
                            "nupm: TLS certificate verification failed. "
                            "Retry without verification? [y/N]: ")
                    except (EOFError, KeyboardInterrupt):
                        answer = ""
                    if answer.strip().lower() in ("y", "yes"):
                        os.environ["NOVIUM_INSECURE_DOWNLOAD"] = "1"
                        return download(url, destination, sha256=sha256,
                                        timeout=timeout, retries=retries)
            if insecure and _ssl_failures(exc):
                continue
            if attempt < retries:
                time.sleep(1 + attempt)
    raise RuntimeError(f"download failed for {url}: {last_error}")


def extract(archive: Path, destination: Path, *, kind: str = "zip") -> Path:
    """Safely extract an archive, rejecting traversal/absolute/unsafe members."""
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    if kind == "zip":
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            for info in infos:
                # tar.exe (fast path below) honours unix symlink entries;
                # reject them up front so no link can be planted.
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError(
                        f"symlink archive member forbidden: {info.filename}")
            members = [info.filename for info in infos]
        _validate_members(members, root)
        # Windows ships tar.exe, which extracts large embedded Python zips
        # noticeably faster than Python's zipfile.
        if WINDOWS and shutil.which("tar"):
            result = subprocess.run(
                ["tar", "-xf", str(archive), "-C", str(destination)],
                capture_output=True, text=True, check=False,
            )
            if result.returncode == 0:
                return destination
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(destination)
    else:
        from .security import SecurityError, safe_extract_tar

        try:
            safe_extract_tar(archive, destination)
        except SecurityError as exc:
            raise ValueError(str(exc)) from exc
    return destination


def _validate_members(names: list[str], root: Path) -> None:
    for name in names:
        normalised = name.replace("\\", "/")
        parts = [part for part in normalised.split("/") if part not in ("", ".")]
        if not parts or ".." in parts or normalised.startswith(("/", "\\")):
            raise ValueError(f"unsafe archive member: {name}")
        target = safe_join(root, *parts)
        if root not in target.parents and target != root:
            raise ValueError(f"unsafe archive member: {name}")


def find_executables(root: Path, names: tuple[str, ...]) -> list[Path]:
    """Locate tool binaries inside an extracted payload."""
    found: list[Path] = []
    for candidate in root.rglob("*"):
        if not candidate.is_file() or candidate.name not in names:
            continue
        if any(part.lower() in ("bin", "scripts") for part in candidate.parts):
            pass  # still valid, just not preferred
        found.append(candidate)
    # Prefer shallow paths and the exact platform executable name.
    found.sort(key=lambda path: (len(path.relative_to(root).parts),
                                 0 if path.name == names[0] else 1))
    return found


# ---------------------------------------------------------------------------
# Installed-state bookkeeping
# ---------------------------------------------------------------------------

def manifest_path() -> Path:
    return tools_root() / MANIFEST


def load_manifest() -> dict[str, Any]:
    path = manifest_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_manifest(data: dict[str, Any]) -> None:
    path = manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        tmp = Path(handle.name)
    tmp.replace(path)


def installed(key: str, version: str = "") -> dict[str, Any] | None:
    entry = load_manifest().get(key)
    if not isinstance(entry, dict):
        return None
    if version and entry.get("version") != version:
        return None
    return entry


# ---------------------------------------------------------------------------
# Installing
# ---------------------------------------------------------------------------

def write_shims(name: str, executables: list[Path], scope: str = "user") -> list[Path]:
    """Write launchers for all names of a tool into the global bin directory."""
    directory = bin_dir(scope)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for exe in executables:
        target_name = exe.stem.lower()
        aliases = {target_name}
        if target_name.startswith("python") or target_name == "python3":
            aliases |= {"python", "python3"}
        if target_name == "uv":
            aliases.add("uv")
        for alias in aliases:
            if WINDOWS:
                cmd = directory / f"{alias}.cmd"
                cmd.write_text(f'@echo off\r\n"{exe}" %*\r\nexit /b %ERRORLEVEL%\r\n',
                               encoding="utf-8")
                ps = directory / f"{alias}.ps1"
                ps.write_text(f'& "{exe}" @args\r\nexit $LASTEXITCODE\r\n',
                              encoding="utf-8")
                written += [cmd, ps]
            else:
                shim = directory / alias
                shim.write_text(
                    f"#!/usr/bin/env bash\nexec {shlex_quote(str(exe))} \"$@\"\n",
                    encoding="utf-8")
                shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                written.append(shim)
    return written


def shlex_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


_PYTHON_INDEX = "https://www.python.org/ftp/python/"


def available_python_versions() -> list[str]:
    """List published Python versions from python.org's FTP index."""
    try:
        request = urllib.request.Request(_PYTHON_INDEX,
                                         headers={"User-Agent": "nupm-installer"})
        with urllib.request.urlopen(request, timeout=30) as response:
            html = response.read().decode("utf-8", errors="replace")
    except (OSError, urllib.error.URLError):
        return []
    found = re.findall(r'href="(\d+\.\d+\.\d+)/"', html)
    return sorted(set(found), key=lambda item: tuple(
        int(part) for part in item.split(".")))


def resolve_python_version(requested: str) -> str:
    """Map an unavailable Python version to the closest published one."""
    versions = available_python_versions()
    if not versions or requested in versions:
        return requested
    wanted = tuple(int(part) for part in requested.split(".")[:3] if part.isdigit())
    below = [v for v in versions if tuple(int(p) for p in v.split(".")) <= wanted]
    if below:
        return below[-1]
    return versions[0]


def install(key: str, version: str = "", *, scope: str = "user",
            sha256: str = "") -> dict[str, Any]:
    """Install a tool from its vendor release archive into NUPM's own store."""
    recipe = RECIPES.get(key.strip().lower())
    if recipe is None:
        raise ValueError(f"no built-in install recipe for {key!r}")
    chosen = (version or recipe.default_version).strip()
    if key == "python":
        resolved = resolve_python_version(chosen)
        if resolved != chosen:
            print(f"nupm: Python {chosen} is not published; using {resolved}",
                  file=sys.stderr)
            chosen = resolved
    url = archive_url(recipe, chosen)
    target = tools_root() / key / chosen
    existing = installed(key, chosen)
    if existing and all(Path(path).is_file() for path in existing.get("exes", [])):
        return {**existing, "url": url, "cached": True}
    if target.exists():
        shutil.rmtree(target)
    from . import progress as _progress
    from .ux import Progress

    interactive = sys.stderr.isatty()
    reporter = Progress(f"fetch {key}") if interactive else None
    try:
        with tempfile.TemporaryDirectory() as temp:
            archive = download(url, Path(temp) / f"{key}.{recipe.archive}",
                               sha256=sha256, progress=reporter)
            # Even the fast tar.exe extraction gets a heartbeat: a single long
            # unpack must never look hung to a user staring at the console.
            with _progress.LiveProgress(f"extract {key}", 1, enabled=interactive):
                extract(archive, target, kind=recipe.archive)
    finally:
        if reporter is not None:
            reporter.finish()
    exes = find_executables(target, recipe.executables)
    if not exes:
        raise RuntimeError(f"no executable found in {recipe.label} archive: {recipe.executables}")
    shims = write_shims(key, exes, scope)
    entry = {
        "version": chosen, "url": url,
        "root": str(target), "exes": [str(exe) for exe in exes],
        "shims": [str(shim) for shim in shims],
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    data = load_manifest()
    data[key] = entry
    save_manifest(data)
    return {**entry, "cached": False}


def archive_kind_from_url(url: str, explicit: str = "") -> str:
    """Infer the archive format from an explicit value or the URL suffix."""
    if explicit:
        kind = explicit.strip().lower().lstrip(".")
        if kind in ("zip", "tar.gz", "tgz", "tar.bz2", "tar.xz", "none"):
            return "tgz" if kind == "tgz" else kind
        raise ValueError(f"unsupported archive type: {explicit}")
    lowered = url.split("?", 1)[0].lower()
    for suffix, kind in ((".tar.gz", "tar.gz"), (".tgz", "tgz"),
                         (".tar.bz2", "tar.bz2"), (".tar.xz", "tar.xz"),
                         (".zip", "zip")):
        if lowered.endswith(suffix):
            return kind
    return "none"  # a plain executable, no extraction needed


@dataclass(frozen=True)
class DownloadCandidate:
    """One downloadable link found on a release/download page."""

    url: str
    label: str
    archive: str
    version: str
    score: int


class _DownloadLinks(HTMLParser):
    """Collect anchor hrefs and their visible text."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href = ""
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        self._href = dict(attrs).get("href") or ""
        self._text = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href:
            self.links.append((self._href, " ".join(self._text).strip()))
            self._href = ""
            self._text = []


_EXTENSIONS = (
    ".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip", ".exe", ".msi",
    ".dmg", ".pkg", ".deb", ".rpm", ".whl", ".tar",
)
_VERSION_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?(?:[-_.]?(?:rc|a|b)\d+)?)")


def infer_tool_name(label: str, url: str) -> str:
    """Derive a short tool name from a link label or URL."""
    text = label or Path(urlparse(url).path).name
    text = _VERSION_RE.sub(" ", text)
    text = re.sub(r"(?i)(windows|win64|win32|linux|macos|darwin|x86_64|amd64|arm64|"
                  r"portable|setup|installer|release|download)", " ", text)
    parts = [part for part in re.split(r"[^A-Za-z0-9_.-]+", text) if part]
    for part in parts:
        if len(part) > 1 and not part.lower().startswith(("http", "www")):
            return part.strip("-_.").lower()
    return "tool"


def discover_downloads(url: str, *, html: str = "", timeout: float = 30.0) -> list[DownloadCandidate]:
    """Fetch a download page and return ranked, de-duplicated download links."""
    if not url.startswith(("https://", "http://", "file://")):
        raise ValueError("page URL must be http(s) or file://")
    if not html:
        request = urllib.request.Request(url, headers={"User-Agent": "nupm-installer"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            html = response.read().decode("utf-8", errors="replace")
    parser = _DownloadLinks()
    parser.feed(html)
    candidates: dict[str, DownloadCandidate] = {}
    for href, text in parser.links:
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        absolute = urljoin(url, href)
        lowered = absolute.split("?", 1)[0].lower()
        if not any(lowered.endswith(ext) for ext in _EXTENSIONS):
            continue
        kind = archive_kind_from_url(absolute)
        version_match = _VERSION_RE.search(f"{text} {absolute}")
        version = version_match.group(1) if version_match else ""
        score = 10
        if WINDOWS and (".exe" in lowered or ".msi" in lowered or "win" in lowered):
            score += 20
        if _platform() == "linux" and (".deb" in lowered or ".rpm" in lowered or "linux" in lowered):
            score += 20
        if _platform() == "darwin" and (".dmg" in lowered or ".pkg" in lowered or "macos" in lowered):
            score += 20
        if _arch() in lowered:
            score += 10
        if version_match:
            score += 5
        candidate = DownloadCandidate(absolute, text or Path(urlparse(absolute).path).name,
                                      kind, version, score)
        previous = candidates.get(absolute)
        if previous is None or candidate.score > previous.score:
            candidates[absolute] = candidate
    return sorted(candidates.values(), key=lambda item: (-item.score, item.label))


def install_custom(
    name: str, url: str, *, version: str = "", archive: str = "",
    executables: tuple[str, ...] = (), sha256: str = "", scope: str = "user",
) -> dict[str, Any]:
    """Install an arbitrary tool from a URL using NUPM's own engine.

    ``executables`` may name files inside the archive; when omitted the tool
    name (plus common suffixes) is searched for automatically. Set
    ``archive='none'`` for a plain executable download.
    """
    key = name.strip().lower()
    if not key:
        raise ValueError("a tool name is required (--name)")
    if not url.startswith(("https://", "http://", "file://")):
        raise ValueError("--from-url must be an http(s) or file:// URL")
    chosen = version.strip() or "custom"
    kind = archive_kind_from_url(url, archive)
    target = tools_root() / key / chosen
    existing = installed(key, chosen)
    if existing and all(Path(path).is_file() for path in existing.get("exes", [])):
        return {**existing, "cached": True}
    if target.exists():
        shutil.rmtree(target)

    suffix = "zip" if kind == "zip" else ("exe" if kind == "none" else kind)
    with tempfile.TemporaryDirectory() as temp:
        destination = Path(temp) / f"{key}.{suffix}"
        download(url, destination, sha256=sha256)
        if kind == "none":
            target.mkdir(parents=True, exist_ok=True)
            exe = target / destination.name
            shutil.copy2(destination, exe)
            exes = [exe]
        else:
            extract(destination, target, kind=kind)
            wanted = executables or (f"{key}.exe", f"{key}.bin", key,
                                     f"{name}.exe", name)
            exes = find_executables(target, tuple(wanted))

    if not exes:
        raise RuntimeError(
            f"no executable found in {url}; pass --exe with a path inside the archive")
    shims = write_shims(key, exes, scope)
    entry = {
        "version": chosen, "url": url, "custom": True,
        "root": str(target), "exes": [str(exe) for exe in exes],
        "shims": [str(shim) for shim in shims],
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    data = load_manifest()
    data[key] = entry
    save_manifest(data)
    return {**entry, "cached": False}


def uninstall(key: str) -> bool:
    entry = installed(key)
    if not entry:
        return False
    root = Path(entry.get("root", ""))
    if root.is_dir():
        shutil.rmtree(root, ignore_errors=True)
    data = load_manifest()
    data.pop(key, None)
    save_manifest(data)
    return True


__all__ = [
    "RECIPES",
    "DownloadCandidate",
    "Recipe",
    "archive_kind_from_url",
    "archive_url",
    "available_python_versions",
    "bin_dir",
    "discover_downloads",
    "download",
    "extract",
    "find_executables",
    "infer_tool_name",
    "install",
    "install_custom",
    "installed",
    "load_manifest",
    "manifest_path",
    "resolve_python_version",
    "tools_root",
    "uninstall",
    "write_shims",
]
