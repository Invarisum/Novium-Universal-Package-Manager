"""Test the registry server end-to-end."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request

from nupm.registry_server import run_server


def main():
    reg_dir = tempfile.mkdtemp()
    proj_dir = tempfile.mkdtemp()
    print(f"Registry: {reg_dir}")
    print(f"Project: {proj_dir}")

    # Create a test novium.json
    manifest = {
        "name": "test-pkg",
        "version": "1.0.0",
        "kind": "lang",
        "description": "Test package",
        "dependencies": {},
    }
    with open(os.path.join(proj_dir, "novium.json"), "w") as f:
        json.dump(manifest, f)

    # Start server
    t = threading.Thread(
        target=lambda: run_server(reg_dir, "127.0.0.1", 18907), daemon=True
    )
    t.start()
    time.sleep(1)

    # Publish using the registry API directly
    bundle_path = os.path.join(proj_dir, "novium.json")
    url = "http://127.0.0.1:18907/packages/test-pkg/1.0.0"
    with open(bundle_path, "rb") as f:
        body = f.read()
    actual_sha = hashlib.sha256(body).hexdigest()
    req = urllib.request.Request(url, data=body, method="PUT")
    req.add_header("Content-Type", "application/octet-stream")
    req.add_header("X-Sha256", actual_sha)
    try:
        r = urllib.request.urlopen(req)
        print(f"Publish status: {r.status}")
        print(f"Publish body: {r.read().decode()}")
    except urllib.error.HTTPError as e:
        print(f"Publish error: {e.code} {e.read().decode()}")

    # Fetch index
    try:
        r = urllib.request.urlopen("http://127.0.0.1:18907/index.json")
        data = json.loads(r.read())
        print(f"Index packages: {list(data.get('packages', {}).keys())}")
    except Exception as e:
        print(f"Index error: {e}")

    print("Test complete")


if __name__ == "__main__":
    main()
