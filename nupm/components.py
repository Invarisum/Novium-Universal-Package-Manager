"""Component-style installs with rustup-like progress output.

Used by ``nupm dev-tools`` (aliases ``nupm dev`` / ``nupm llama``) to install
llama.cpp and the surrounding developer toolchain. Downloads run in parallel,
each with its own bar, transfer rate and ETA, then each component is unpacked
and registered in NUPM's tool store with a short ``installed`` summary.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sys
import time
import urllib.request
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import progress

#: Rust toolchain pinned by the installer (overridable for mirrors/releases).
RUST_VERSION = os.environ.get("NOVIUM_RUST_VERSION", "1.100.1")
RUST_DATE = os.environ.get("NOVIUM_RUST_DATE", "2026-11-27")
RUST_COMPONENTS = ("cargo", "clippy", "rust-docs", "rust-std")


def _machine_arch() -> str:
    """Normalized host arch (``x86_64`` | ``arm64`` | ...).

    ``platform.machine()`` is the real CPU on POSIX; on Windows an emulated
    x86 Python reports AMD64 from ``PROCESSOR_ARCHITECTURE``, so the native
    ``PROCESSOR_ARCHITEW6432`` (ARM64 under emulation) wins.
    """
    if sys.platform.startswith("win"):
        machine = (os.environ.get("PROCESSOR_ARCHITEW6432")
                   or os.environ.get("PROCESSOR_ARCHITECTURE", "")).lower()
        if machine:
            return {"amd64": "x86_64", "x64": "x86_64",
                    "aarch64": "arm64"}.get(machine, machine)
    machine = (platform.machine() or "").lower()
    return {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(machine, machine)


def _offline() -> bool:
    return os.environ.get("NOVIUM_OFFLINE", "").strip().lower() in (
        "1", "true", "yes", "on")


def _rust_target() -> str:
    arch = "aarch64" if _machine_arch() == "arm64" else "x86_64"
    if sys.platform.startswith("win"):
        return f"{arch}-pc-windows-msvc"
    if sys.platform.startswith("darwin"):
        return f"{arch}-apple-darwin"
    return f"{arch}-unknown-linux-gnu"


def _llama_release() -> tuple[str, str] | None:
    """Return (download URL, tag) for the latest llama.cpp release asset."""
    override = os.environ.get("NOVIUM_LLAMA_URL", "").strip()
    if override:
        return override, os.environ.get("NOVIUM_LLAMA_VERSION", "custom")
    if _offline():
        # Air-gapped: never pay a network timeout resolving "latest".
        return None
    try:
        request = urllib.request.Request(
            "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest",
            headers={"User-Agent": "novium-upm", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not isinstance(data, dict):
            return None
        tag = str(data.get("tag_name", ""))
        arm = _machine_arch() == "arm64"
        if sys.platform.startswith("win"):
            tokens = ["win-arm64", "win-cpu-arm64"] if arm else \
                ["win-cpu-x64", "win-x64", "windows-x64"]
        elif sys.platform.startswith("darwin"):
            tokens = ["macos-arm64", "mac-arm64"] if arm else \
                ["macos-x64", "mac-x64"]
        else:
            tokens = ["linux-arm64", "aarch64-linux"] if arm else ["linux-x64"]
        assets = data.get("assets") or []
        if not isinstance(assets, list):
            return None
        for token in tokens:
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name", ""))
                url = str(asset.get("browser_download_url", ""))
                if url and "bin" in name and token in name and name.endswith(".zip"):
                    return url, tag
    except Exception:
        pass
    return None


@dataclass
class Component:
    """One downloadable component of a component-style install."""

    name: str
    url: str
    version: str = "*"
    archive: str = "zip"
    executables: tuple[str, ...] = ()
    sha256: str = ""
    destination: Path | None = None
    downloaded: int = 0
    error: str = ""
    started: float = field(default_factory=time.monotonic)


def _rust_components() -> list[Component]:
    target = _rust_target()
    return [
        Component(
            name=name,
            url=(f"https://static.rust-lang.org/dist/{RUST_DATE}/"
                 f"{name}-{RUST_VERSION}-{target}.zip"),
            version=RUST_VERSION,
            executables=("cargo.exe", "cargo", "rustc.exe", "rustc", "clippy-driver.exe"),
        )
        for name in RUST_COMPONENTS
    ]


def _cached_archive_ok(dest: Path, item: Component) -> bool:
    """True when a previously downloaded archive at ``dest`` is reusable.

    With a pinned sha256 the digest must match; ZIPs (every component here
    is one) must additionally pass a full integrity test so a truncated
    earlier download is never mistaken for a good offline cache entry.
    """
    try:
        if not dest.is_file() or dest.stat().st_size == 0:
            return False
    except OSError:
        return False
    if item.sha256:
        digest = hashlib.sha256()
        try:
            with dest.open("rb") as fh:
                while chunk := fh.read(1 << 20):
                    digest.update(chunk)
        except OSError:
            return False
        return digest.hexdigest().lower() == item.sha256.strip().lower()
    if item.archive == "zip" or dest.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(dest) as zf:
                return zf.testzip() is None
        except (OSError, zipfile.BadZipFile):
            return False
    return True


def components_for_devtools(*, offline: bool | None = None) -> list[Component]:
    """Build the llama.cpp + Rust toolchain component list."""
    items: list[Component] = []
    llama = None if (offline if offline is not None else _offline()) \
        and not os.environ.get("NOVIUM_LLAMA_URL", "").strip() \
        else _llama_release()
    if llama is None:
        print("warn: could not resolve the latest llama.cpp release; "
              "set NOVIUM_LLAMA_URL to a release ZIP to install it", file=sys.stderr)
    else:
        url, tag = llama
        items.append(Component(name="llama.cpp", url=url, version=tag,
                               executables=("llama-server.exe", "llama-cli.exe",
                                            "llama-server", "llama-cli")))
    items.extend(_rust_components())
    return items


def _reporter(component: Component) -> Callable[[int, int | None], None]:
    def report(done: int, total: int | None) -> None:
        component.downloaded = done
        if not sys.stderr.isatty():
            return
        elapsed = max(0.001, time.monotonic() - component.started)
        rate = done / elapsed
        if rate >= 1 << 20:
            speed = f"{rate / (1 << 20):.2f} MiB/s"
        else:
            speed = f"{rate / 1024:.2f} KiB/s"
        if total and rate > 0:
            pct = min(100.0, done / total * 100)
            eta = max(0, total - done) / rate
            bar = progress.bar(pct, 10)
            line = (f"\r{component.name:<12} downloading {bar} "
                    f"{progress_human(done)} ({speed}, ETA: {eta:.0f}s)")
        else:
            line = (f"\r{component.name:<12} downloading {progress_human(done)} "
                    f"({speed})")
        sys.stderr.write(line)
        sys.stderr.flush()

    return report


def progress_human(count: int | float) -> str:
    value = float(count)
    for unit in ("MiB", "KiB"):
        step = 1 << 20 if unit == "MiB" else 1 << 10
        if value >= step:
            return f"{value / step:.2f} {unit}"
    return f"{int(value)} B"


def install_components(components: list[Component], *, jobs: int = 4,
                       offline: bool | None = None) -> int:
    """Download components in parallel, then install them into NUPM's store.

    Archives already present in the component cache are reused without any
    network round-trip. With ``offline`` (or ``NOVIUM_OFFLINE=1``) a missing
    cache entry is a clear per-component error instead of a download attempt,
    so air-gapped installs fail fast and can succeed fully from cache.
    """
    from . import downloader, engine

    if offline is None:
        offline = _offline()
    if not components:
        print("nupm dev-tools: nothing to install", file=sys.stderr)
        return 1
    print(f"info: {'using cached archives for' if offline else 'downloading'} "
          f"{len(components)} components", file=sys.stderr)
    cache = downloader.max_bytes_default()
    work = engine.tools_root() / "_components"
    work.mkdir(parents=True, exist_ok=True)

    def fetch(item: Component) -> Component:
        dest = work / f"{item.name.replace('/', '_')}-{item.version}.{item.archive}"
        if _cached_archive_ok(dest, item):
            item.destination = dest
            return item
        if offline:
            item.error = ("offline: archive not in local cache "
                          f"({dest.name}); re-run online once to populate it")
            return item
        try:
            downloader.download(item.url, dest, expected_hash=item.sha256,
                                timeout=180, max_bytes=cache,
                                progress=_reporter(item))
            if sys.stderr.isatty():
                sys.stderr.write("\n")
            item.destination = dest
        except Exception as exc:  # keep going; report at the end
            item.error = str(exc)
        return item

    with ThreadPoolExecutor(max_workers=max(1, min(jobs, len(components)))) as pool:
        downloaded = list(pool.map(fetch, components))

    installed = 0
    manifest = engine.load_manifest()
    for item in downloaded:
        if item.error:
            print(f"warn: {item.name}: {item.error}", file=sys.stderr)
            continue
        assert item.destination is not None
        target = engine.tools_root() / item.name.replace("/", "_") / item.version
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        engine.extract(item.destination, target, kind=item.archive)
        exes = engine.find_executables(target, item.executables)
        if not exes:
            print(f"warn: {item.name}: no executable found in archive", file=sys.stderr)
            continue
        shims = engine.write_shims(item.name, exes, "user")
        size = item.destination.stat().st_size
        print(f"{item.name:<12} installed  {progress_human(size)}")
        manifest[item.name.replace("/", "_")] = {
            "version": item.version, "url": item.url, "root": str(target),
            "exes": [str(exe) for exe in exes], "shims": [str(shim) for shim in shims],
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        installed += 1
    engine.save_manifest(manifest)
    return 0 if installed else 1


__all__ = ["Component", "components_for_devtools", "install_components", "progress_human"]
