"""Simple test to debug the registry server."""
from __future__ import annotations

import tempfile
import threading
import time
import urllib.error
import urllib.request

from nupm.registry_server import run_server


def main():
    reg_dir = tempfile.mkdtemp()
    print(f"Registry: {reg_dir}")

    port = 18912
    t = threading.Thread(
        target=lambda: run_server(reg_dir, "127.0.0.1", port), daemon=True
    )
    t.start()
    time.sleep(1)

    registry_url = f"http://127.0.0.1:{port}"
    print(f"Registry URL: {registry_url}")

    # Test health
    try:
        r = urllib.request.urlopen(f"{registry_url}/health")
        print(f"Health: {r.status} {r.read().decode()}")
    except Exception as e:
        print(f"Health error: {e}")

    # Test index
    try:
        r = urllib.request.urlopen(f"{registry_url}/index.json")
        print(f"Index: {r.status} {r.read().decode()}")
    except urllib.error.HTTPError as e:
        print(f"Index HTTP error: {e.code} {e.read().decode()}")
    except Exception as e:
        print(f"Index error: {type(e).__name__}: {e}")

    print("Test complete")


if __name__ == "__main__":
    main()
