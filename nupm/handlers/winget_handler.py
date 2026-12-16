"""Novium Winget Handler: Installs Windows packages (.exe/.msi) directly
through nupm's own download + silent-install pipeline, rather than shelling
out to the winget CLI.

Registry entries of ``kind: winget`` carry a direct download URL and SHA-256
for the installer artifact. This handler:

1. Receives the already-downloaded installer from the cache.
2. Runs it silently (``/silent`` / ``/S`` / ``/quiet`` / ``/qn`` depending on
   installer type) so the user never sees a UI.
3. Records the install in ``.novium-packages.json`` for auditability.

Packages NOT present in the registry fall back to the winget CLI via the
onboarding module (see ``nupm.onboard._winget``).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class WingetHandler(PackageHandler):
    """Installs Windows winget packages (.exe/.msi/.msix) directly.

    The installer binary is expected to already be present in the Novium
    cache (downloaded by the install engine from the registry URL). This
    handler runs it silently and records metadata.
    """

    @property
    def kind(self) -> str:
        return "winget"

    # Silent-install switches by installer type.
    _SILENT_SWITCHES = {
        "exe": ["/S", "/silent", "/quiet", "/qn", "/norestart"],
        "msi": ["/qn", "/norestart"],
        "msix": [],
        "inno": ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"],
        "wix": ["/qn", "/norestart"],
        "nullsoft": ["/S"],
        "installshield": ["/s", "/v\" /qn\""],
    }

    def install(self, node: ResolvedNode, project_dir: Path,
                cache: PackageCache) -> Path:
        """Download/run the Windows installer silently.

        The artifact has already been fetched to the cache by the install
        engine. We locate the cached archive, then invoke it with silent
        switches appropriate to its installer type.
        """
        store_dir = safe_join(
            project_dir, ".novium", "packages", node.name, str(node.version))
        store_dir.mkdir(parents=True, exist_ok=True)

        # Locate the cached installer artifact.
        cached = cache.get(node.name, node.version, self.kind)
        installer_path: Path | None = None
        if cached and cached.path.is_file():
            installer_path = cached.path
        elif cached and cached.path.is_dir():
            # Prefer the first executable/msi in the cached dir.
            for cand in sorted(cached.path.rglob("*")):
                if cand.is_file() and cand.suffix.lower() in (
                        ".exe", ".msi", ".msix", ".msixbundle"):
                    installer_path = cand
                    break

        if installer_path is None:
            # Fall back to node.source if it's a local path.
            src = Path(node.source or "")
            if src.exists() and src.is_file():
                installer_path = src

        # Record metadata even if we can't run the installer (e.g. non-Windows
        # host, or no executable found).
        meta = {
            "name": node.name,
            "version": str(node.version),
            "kind": self.kind,
            "checksum": node.checksum,
            "options": node.options,
            "winget_id": node.options.get("winget_id", ""),
            "winget_publisher": node.options.get("winget_publisher", ""),
            "winget_arch": node.options.get("winget_arch", ""),
            "winget_type": node.options.get("winget_type", ""),
        }
        meta_path = store_dir / ".novium-package.json"
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

        if installer_path is None:
            print(f"     warning: no installer artifact found for {node.name}")
            return store_dir

        # Copy the installer into the project store for audit/re-install.
        target = store_dir / installer_path.name
        if not target.exists():
            try:
                shutil.copy2(installer_path, target)
            except (OSError, shutil.Error):
                target = installer_path  # run from cache if copy fails

        # Run the installer silently (Windows only).
        if sys.platform.startswith("win"):
            self._run_silent(target, node.options.get("winget_type", "exe"))
        else:
            print(f"     note: {node.name} is a Windows winget package; "
                  f"installer staged at {target} (not executed on {sys.platform})")

        return store_dir

    # ------------------------------------------------------------------ #
    # Silent-install helpers
    # ------------------------------------------------------------------ #

    def _run_silent(self, installer: Path, installer_type: str) -> None:
        """Run the installer with silent switches appropriate to its type."""
        switches = self._SILENT_SWITCHES.get(installer_type.lower(),
                                              self._SILENT_SWITCHES["exe"])
        # Try each switch until one succeeds (exit code 0 or 3010).
        last_error: str | None = None
        for switch in switches:
            try:
                result = subprocess.run(
                    [str(installer), switch],
                    capture_output=True, text=True, timeout=600,
                )
                if result.returncode in (0, 3010):
                    print(f"     installed {installer.name} "
                          f"(silent switch: {switch})")
                    return
                last_error = (
                    f"exit {result.returncode}: "
                    f"{(result.stderr or result.stdout or '').strip()[:200]}"
                )
            except FileNotFoundError:
                last_error = "installer not executable"
                break
            except subprocess.TimeoutExpired:
                last_error = "installer timed out"
                break
            except OSError as exc:
                last_error = str(exc)
                break

        if last_error:
            print(f"     warning: silent install of {installer.name} "
                  f"failed: {last_error}", file=sys.stderr)

    def post_install(self, project_dir: Path,
                     all_installed: list[ResolvedNode]) -> None:
        """No-op post-install for winget packages (no module registry needed)."""
        pass
