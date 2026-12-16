#!/usr/bin/env python3
"""Merge per-job CI coverage data files into one report gated at 100%.

Each platform workflow uploads its ``.coverage`` data as an artifact.
This script collects every ``.coverage`` file under the artifacts root,
combines them with a ``[paths]`` mapping that normalises the
runner-specific checkout prefixes (GitHub-hosted Linux/macOS/Windows
runners and a local checkout) onto the canonical workspace path, and
fails unless the merged statement+branch coverage is 100%.

Usage:
    python scripts/combine_ci_coverage.py --artifacts <dir> \
        --workspace <checkout-dir> --repo <repo-name>
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile


def _collect(artifacts_root: str) -> list[str]:
    found = []
    for path in sorted(glob.glob(os.path.join(artifacts_root, "**", ".coverage"),
                                 recursive=True)):
        # Skip any previous combine output directory.
        if os.path.basename(os.path.dirname(path)) == "combine":
            continue
        found.append(path)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", required=True,
                        help="root containing per-job .coverage artifact dirs")
    parser.add_argument("--workspace", required=True,
                        help="canonical checkout path for [paths] mapping")
    parser.add_argument("--repo", required=True,
                        help="repository name (path component on runners)")
    parser.add_argument("--fail-under", type=float, default=100.0)
    args = parser.parse_args()

    data_files = _collect(args.artifacts)
    if not data_files:
        print(f"no .coverage data files under {args.artifacts}", file=sys.stderr)
        return 2
    print(f"combining {len(data_files)} coverage data files")

    workspace = args.workspace.replace("\\", "/").rstrip("/") + "/"
    prefixes = [
        workspace,
        f"/home/runner/work/{args.repo}/{args.repo}/",
        f"D:/a/{args.repo}/{args.repo}/",
        f"/Users/runner/work/{args.repo}/{args.repo}/",
    ]

    with tempfile.TemporaryDirectory(prefix="nupm-cov-combine-") as td:
        for i, src in enumerate(data_files):
            shutil.copyfile(src, os.path.join(td, f".coverage.part{i}"))
        rc = os.path.join(td, ".coveragerc")
        with open(rc, "w", encoding="utf-8") as fh:
            fh.write("[paths]\nsource =\n")
            for prefix in prefixes:
                fh.write(f"    {prefix}\n")
        env = dict(os.environ, COVERAGE_RCFILE=rc)
        combined = subprocess.run(
            [sys.executable, "-m", "coverage", "combine"],
            cwd=td, env=env, capture_output=True, text=True)
        if combined.returncode != 0:
            print(combined.stdout[-2000:], file=sys.stderr)
            print(combined.stderr[-2000:], file=sys.stderr)
            return combined.returncode
        combined_path = os.path.join(td, ".coverage")
        if not os.path.exists(combined_path):
            print("combine produced no output data file", file=sys.stderr)
            return 2
        dest = os.path.join(args.workspace, ".coverage")
        shutil.copyfile(combined_path, dest)

    report = subprocess.run(
        [sys.executable, "-m", "coverage", "report",
         f"--fail-under={args.fail_under:g}"],
        cwd=args.workspace, capture_output=True, text=True)
    print(report.stdout)
    if report.stderr:
        print(report.stderr, file=sys.stderr)
    return report.returncode


if __name__ == "__main__":
    raise SystemExit(main())
