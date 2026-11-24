"""Reproducible micro-benchmarks for NUPM (stdlib only).

Reports the numbers users actually feel: cold CLI startup, parser/command
latency, tool-detection latency, local registry load and the throughput of the
install-time verify/copy path (extrapolated to an installer ETA). All timings
are medians of several runs; no network is touched unless asked.
"""
from __future__ import annotations

import hashlib
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

MB = 1024 * 1024
_STARTUP_CODE = "import nupm.cli; from nupm.cli import build_parser; build_parser()"


def _timed(fn, runs: int) -> dict[str, float]:
    """Return best/median milliseconds for ``runs`` calls of ``fn``."""
    samples: list[float] = []
    for _ in range(max(1, runs)):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000)
    return {"best_ms": min(samples), "median_ms": statistics.median(samples)}


def startup_latency(runs: int = 3) -> dict[str, float]:
    """Cold process: import NUPM's CLI and build the full argument parser."""

    def run() -> None:
        subprocess.run([sys.executable, "-c", _STARTUP_CODE], check=False,
                       capture_output=True, timeout=60)

    result = _timed(run, runs)
    result["ops_per_s"] = 1000 / result["median_ms"] if result["median_ms"] else 0
    return result


def parser_latency(runs: int = 3) -> dict[str, float]:
    from .cli import build_parser

    result = _timed(lambda: build_parser(), runs)
    result["ops_per_s"] = 1000 / result["median_ms"] if result["median_ms"] else 0
    return result


def tool_scan_latency(runs: int = 2) -> dict[str, float]:
    from .software import detect_tools

    result = _timed(lambda: detect_tools(["python", "git", "cmake"], refresh=True), runs)
    result["ops_per_s"] = 1000 / result["median_ms"] if result["median_ms"] else 0
    return result


def registry_latency(runs: int = 3) -> dict[str, float] | None:
    """Local bundled registry; never reaches the network."""
    from .registry import PackageRegistry

    index = Path(__file__).resolve().parent.parent / "registry" / "registry.json"
    if not index.is_file():
        return None
    result = _timed(lambda: PackageRegistry(str(index)).load_index(), runs)
    result["ops_per_s"] = 1000 / result["median_ms"] if result["median_ms"] else 0
    return result


def install_throughput(size_mb: int = 150, runs: int = 2) -> dict[str, float]:
    """Measure the copy + SHA-256 verify path on a disk-backed sample.

    The sample is 8 MiB; throughput is extrapolated linearly to ``size_mb`` so
    the ETA reflects the same work an installer performs on a large archive.
    """
    sample = 8 * MB
    data = os.urandom(sample)

    def run() -> None:
        # mkstemp + close: Windows will not reopen a still-open NamedTemporaryFile.
        fd, path = tempfile.mkstemp()
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            digest = hashlib.sha256()
            with open(path, "rb") as source:
                for chunk in iter(lambda: source.read(1 << 20), b""):
                    digest.update(chunk)
        finally:
            os.unlink(path)

    result = _timed(run, runs)
    rate = sample / (result["median_ms"] / 1000) if result["median_ms"] else 0
    result.update({
        "sample_mb": sample / MB,
        "mb_per_s": rate / MB,
        "size_mb": size_mb,
        "eta_s": (size_mb * MB / rate) if rate else 0,
    })
    return result


def measure(*, runs: int = 3, size_mb: int = 150) -> dict[str, Any]:
    return {
        "runs": runs,
        "startup": startup_latency(runs),
        "parser": parser_latency(runs),
        "tool_scan": tool_scan_latency(max(1, runs - 1)),
        "registry": registry_latency(runs),
        "install": install_throughput(size_mb, max(1, runs - 1)),
    }


def format_report(data: dict[str, Any]) -> str:
    """Render the measurements as a themed panel."""
    from . import theme

    def ms(entry: dict[str, float] | None) -> str:
        if not entry:
            return "skipped"
        return f"{entry['median_ms']:.1f} ms"

    rows = [
        ("cold CLI startup", ms(data["startup"])),
        ("parser build", f"{ms(data['parser'])}  ({data['parser']['ops_per_s']:.0f} ops/s)"),
        ("tool scan (3 tools)", ms(data["tool_scan"])),
        ("registry index (local)", ms(data.get("registry"))),
    ]
    install = data["install"]
    rows.append((
        f"install verify/copy ({install['size_mb']:.0f} MB)",
        f"{install['mb_per_s']:.0f} MB/s  ->  ETA {install['eta_s']:.1f} s",
    ))
    lines = [f"  {label:<34} {detail}" for label, detail in rows]
    return theme.panel("Benchmarks  (median of runs)", lines, width=74)
