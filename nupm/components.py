"""Component-style installs with rustup-like progress output.

Used by ``nupm dev-tools`` (aliases ``nupm dev`` / ``nupm llama``) to install
llama.cpp and the surrounding developer toolchain. Downloads run in parallel,
each with its own bar, transfer rate and ETA, then each component is unpacked
and registered in NUPM's tool store with a short ``installed`` summary.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import progress

#: Rust toolchain pinned by the installer (overridable for mirrors/releases).
RUST_VERSION = os.environ.get("NOVIUM_RUST_VERSION", "1.100.1")
RUST_DATE = os.environ.get("NOVIUM_RUST_DATE", "2026-11-27")
RUST_COMPONENTS = ("cargo", "clippy", "rust-docs", "rust-std")


def _rust_target() -> str:
    if sys.platform.startswith("win"):
        return ("aarch64-pc-windows-msvc" if os.environ.get("PROCESSOR_ARCHITECTURE") == "ARM64"
                else "x86_64-pc-windows-msvc")
    if sys.platform.startswith("darwin"):
        return "aarch64-apple-darwin"
    return "x86_64-unknown-linux-gnu"


def _llama_release() -> tuple[str, str] | None:
    """Return (download URL, tag) for the latest llama.cpp release asset."""
    override = os.environ.get("NOVIUM_LLAMA_URL", "").strip()
    if override:
        return override, os.environ.get("NOVIUM_LLAMA_VERSION", "custom")
    try:
        request = urllib.request.Request(
            "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest",
            headers={"User-Agent": "novium-upm", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        tag = str(data.get("tag_name", ""))
        platform = ("win-cpu-x64" if sys.platform.startswith("win") else
                    "mac-arm64" if sys.platform.startswith("darwin") else "linux-x64")
        for asset in data.get("assets", []):
            name = str(asset.get("name", ""))
            if "bin" in name and platform.split("-")[-1] in name and name.endswith(".zip"):
                return str(asset["browser_download_url"]), tag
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


def components_for_devtools() -> list[Component]:
    """Build the llama.cpp + Rust toolchain component list."""
    items: list[Component] = []
    llama = _llama_release()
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


def install_components(components: list[Component], *, jobs: int = 4) -> int:
    """Download components in parallel, then install them into NUPM's store."""
    from . import downloader, engine

    if not components:
        print("nupm dev-tools: nothing to install", file=sys.stderr)
        return 1
    print(f"info: downloading {len(components)} components", file=sys.stderr)
    cache = downloader.max_bytes_default()
    work = engine.tools_root() / "_components"
    work.mkdir(parents=True, exist_ok=True)

    def fetch(item: Component) -> Component:
        dest = work / f"{item.name.replace('/', '_')}-{item.version}.{item.archive}"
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
