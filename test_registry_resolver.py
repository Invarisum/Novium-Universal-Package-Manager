"""Test the registry resolver end-to-end."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time

from nupm.registry_resolver import resolve_and_lock
from nupm.registry_server import run_server


def main():
    reg_dir = tempfile.mkdtemp()
    proj_dir = tempfile.mkdtemp()
    print(f"Registry: {reg_dir}")
    print(f"Project: {proj_dir}")

    # Create a test package
    manifest = {
        "name": "test-pkg",
        "version": "1.0.0",
        "kind": "lang",
        "description": "Test package",
        "dependencies": {},
    }
    with open(os.path.join(proj_dir, "novium.json"), "w") as f:
        json.dump(manifest, f)

    # Create package archive
    pkgs_dir = os.path.join(reg_dir, "pkgs", "test-pkg")
    os.makedirs(pkgs_dir, exist_ok=True)
    archive_path = os.path.join(pkgs_dir, "test-pkg-1.0.0.nupkg")
    shutil.copy(os.path.join(proj_dir, "novium.json"), archive_path)
    with open(archive_path, "rb") as f:
        actual_sha = hashlib.sha256(f.read()).hexdigest()

    # Create index
    index = {
        "packages": {
            "test-pkg": {
                "1.0.0": {
                    "name": "test-pkg",
                    "version": "1.0.0",
                    "kind": "lang",
                    "url": archive_path.replace("\\", "/"),
                    "sha256": actual_sha,
                    "dependencies": {},
                    "options": {},
                }
            }
        }
    }
    with open(os.path.join(reg_dir, "registry.json"), "w") as f:
        json.dump(index, f)

    # Start server
    port = 18912
    t = threading.Thread(
        target=lambda: run_server(reg_dir, "127.0.0.1", port), daemon=True
    )
    t.start()
    time.sleep(1)

    registry_url = f"http://127.0.0.1:{port}"
    print(f"Registry URL: {registry_url}")

    # Test resolve_and_lock
    lock_dir = tempfile.mkdtemp()
    try:
        lockfile = resolve_and_lock(
            registry_url,
            {"test-pkg": "^1.0.0"},
            output_path=lock_dir,
        )
        print("Resolve OK!")
        print(f"  Package count: {len(lockfile.packages)}")
        for name, entry in lockfile.packages.items():
            print(f"  {name}@{entry.version} (kind={entry.kind}, sha256={entry.checksum[:8]}...)")
    except Exception as e:
        print(f"Resolve error: {type(e).__name__}: {e}")
        return

    print("Test complete")


if __name__ == "__main__":
    main()
