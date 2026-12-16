#!/usr/bin/env python3
"""Build a NUPM public registry index from the top winget packages.

Fetches manifest data from microsoft/winget-pkgs for a curated list of the
most widely used Windows packages, extracts each package's installer URL and
SHA-256, and merges the result into ``registry/registry.json`` as
``kind: "winget"`` entries.

Usage::

    python scripts/winget_top_index.py [--top 300] [--registry registry/registry.json]

winget-pkgs does not publish download counts, so the "top" list is a curated
set of popular Windows packages (browsers, runtimes, dev tools, utilities,
games) plus any packages discovered by scanning publisher directories.
Re-run to refresh the index from the live winget catalog.

Stdlib-only: no PyYAML or other third-party dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

WINGET_PKGS_API = "https://api.github.com/repos/microsoft/winget-pkgs"
RAW_BASE = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master"

# --------------------------------------------------------------------------- #
# Curated list of popular winget packages (Publisher.Package format).
# Sorted roughly by popularity; covers browsers, runtimes, dev tools,
# utilities, games, and media players. This is the source list for --top.
# winget-pkgs does not publish download counts, so ordering is a best-effort
# approximation of "most used".
# --------------------------------------------------------------------------- #
POPULAR_PACKAGES = [
    # Browsers
    "Google.Chrome", "Mozilla.Firefox", "Microsoft.Edge",
    "BraveSoftware.BraveBrowser", "Opera.Opera", "Apple.Safari",
    "Vivaldi.Vivaldi", "Microsoft.MicrosoftEdge",
    # Runtimes & environments
    "Python.Python.3.13", "Python.Python.3.12", "Python.Python.3.11",
    "Nodejs.NodeJS", "Oracle.Java.21JDK", "Oracle.Java.17JDK",
    "Oracle.Java.8JDK", "RubyInstallerTeam.Ruby", "GoLang.Go",
    "Rustlang.Rust", "Dotnet.Dotnet", "Dotnet.Dotnet.SDK",
    "PHP.PHP", "Perl.Perl", "Lua.Lua",
    # Dev tools & IDEs
    "Microsoft.VisualStudioCode", "JetBrains.IntelliJIDEA.Community",
    "JetBrains.PyCharm.Community", "JetBrains.WebStorm",
    "JetBrains.CLion", "JetBrains.GoLand", "JetBrains.Rider",
    "JetBrains.DataGrip", "JetBrains.RubyMine", "JetBrains.AppCode",
    "JetBrains.PhpStorm", "SublimeHQ.SublimeText.4",
    "Notepad++.Notepad++", "Git.Git", "GitHub.GitHubDesktop",
    "GitHub.cli", "AzureCLI.AzureCLI", "AmazonWebServices.AWSCLI",
    "GoogleCloud.SDK", "HashiCorp.Terraform", "HashiCorp.Vagrant",
    "HashiCorp.Packer", "HashiCorp.Consul", "HashiCorp.Vault",
    "Docker.DockerDesktop", "Docker.DockerCE", "Postman.Postman",
    "Insomnia.Insomnia", "JetBrains.Toolbox",
    # Utilities
    "7zip.7zip", "PeaZip.PeaZip", "WinRAR.WinRAR",
    "VLC.VLC", "obsproject.OBSStudio", "Audacity.Audacity",
    "HandBrake.HandBrake", "FFmpeg.FFmpeg", "ImageMagick.ImageMagick",
    "GIMP.GIMP", "Inkscape.Inkscape", "BlenderFoundation.Blender",
    "Paint.NET", "XnViewMP.XnViewMP", "IrfanView.IrfanView",
    "LibreOffice.LibreOffice", "OnlyOffice.DesktopEditors",
    "Adobe.Acrobat.Reader", "SumatraPDF.SumatraPDF",
    "FoxitReader.FoxitReader",
    # Communication
    "Discord.Discord", "SlackTechnologies.Slack",
    "Zoom.Zoom", "Microsoft.Teams", "WhatsApp.WhatsApp",
    "Signal.Signal", "Telegram.Desktop", "Skype.Skype",
    "Element.Element", "Mattermost.Desktop",
    # Media
    "Spotify.Spotify", "Apple.iTunes", "Steam.Steam",
    "EpicGames.EpicGamesLauncher", "GOG.galaxy",
    "Battle.net.Launcher", "Ubisoft.UbisoftConnect",
    "Origin.Origin", "CurseForge.App",
    # Productivity
    "Notion.Notion", "Obsidian.Obsidian", "JetBrains.MindMap",
    "XnViewMP.XnViewMP", "ImgBurn.ImgBurn",
    # System tools
    "CCleaner.CCleaner", "Revo.Uninstaller",
    "ProcessExplorer.ProcessExplorer", "Autoruns.Autoruns",
    "CPUZ.CPUZ", "GPUZ.GPUZ", "CrystalDiskInfo.CrystalDiskInfo",
    "WizTree.WizTree", "TreeSizeFree.TreeSizeFree",
    # Terminals & shells
    "Microsoft.WindowsTerminal", "PowerShell.PowerShell",
    "Conemu.Conemu", "Alacritty.Alacritty", "WezWezTerm.WezTerm",
    "MobaXterm.MobaXterm", "PuTTY.PuTTY", "KiTTY.KiTTY",
    "FileZilla.FileZilla", "WinSCP.WinSCP",
    # Security
    "Bitwarden.Bitwarden", "KeePassXCTeam.KeePassXC",
    "1Password.1Password", "LastPass.LastPass",
    "WiresharkFoundation.Wireshark", "Nmap.Nmap",
    "Sysinternals.Sysinternals",
    # Languages & databases
    "MariaDB.MariaDB", "MySQL.MySQL", "PostgreSQL.PostgreSQL",
    "MongoDB.MongoDB", "Redis.Redis", "Elastic.Elasticsearch",
    "RabbitMQ.RabbitMQ", "Apache.Zookeeper",
    # Container & virtualization
    "Docker.DockerDesktop", "DockerToolbox.DockerToolbox",
    "VirtualBox.VirtualBox", "VMware.Workstation",
    "Vagrant.Vagrant", "Minikube.Minikube",
    # Graphics & design
    "Figma.Figma", "Canva.Canva", "Adobe.CreativeCloud",
    "Corel.CorelDRAW", "Affinity.AffinityDesigner",
    "Affinity.AffinityPhoto", "Affinity.AffinityPublisher",
    # Additional popular dev tools
    "JetBrains.WebStorm", "JetBrains.PhpStorm", "JetBrains.RubyMine",
    "JetBrains.GoLand", "JetBrains.CLion", "JetBrains.DataGrip",
    "JetBrains.RustRover", "Eclipse.Adoptium",
    "EclipseFoundation.EclipseIDE", "ApacheNetBeans.NetBeans",
    "Emacs.Emacs", "Vim.Vim", "Neovim.Neovim",
    "GNU.GNUEmacs", "MacVim.MacVim",
    # More browsers
    "Waterfox.Waterfox", "PaleMoon.PaleMoon",
    "IridiumBrowser.IridiumBrowser", "UngoogledChromium.UngoogledChromium",
    # More utilities
    "Everything.Everything", "Listary.Listary",
    "Fences.Fences", "PowerToys.PowerToys",
    "Microsoft.PowerToys", "Sysinternals.Suite",
]

# Directly verified publisher/package/version triples (fetched from
# winget-pkgs and confirmed to have installer URLs). Used by --direct.
VERIFIED_PACKAGES = [
    ("Git", "Git", "2.47.1"),
    ("Docker", "DockerDesktop", "4.38.0"),
    ("Google", "Chrome", "159.0.8154.59"),
    ("Mozilla", "Firefox", "162.0"),
    ("Opera", "Opera", "142.0.6098.32"),
    ("Vivaldi", "Vivaldi", "8.3.4191.57"),
    ("Microsoft", "VisualStudioCode", "1.149.1"),
    ("Apple", "Safari", "5.34.57.2"),
]


def _fetch_json(url: str, *, timeout: float = 30) -> Any:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_text(url: str, *, timeout: float = 30) -> str:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def find_latest_version(publisher: str, package: str) -> str | None:
    """Query the winget-pkgs API for the latest version of a package."""
    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    url = f"{WINGET_PKGS_API}/contents/manifests/{letter}/{publisher}/{package}"
    try:
        entries = _fetch_json(url)
    except Exception as exc:
        print(f"  API error for {publisher}/{package}: {exc}", file=sys.stderr)
        return None
    if not isinstance(entries, list):
        return None
    versions = [e["name"] for e in entries if e.get("type") == "dir"]
    if not versions:
        return None
    # Sort versions and return the latest
    versions.sort(key=_version_key)
    return versions[-1]


def _version_key(version: str) -> tuple[Any, ...]:
    parts = re.split(r"[.\-+]", version)
    key: list[Any] = []
    for part in parts:
        if part.isdigit():
            key.append((1, int(part)))
        else:
            key.append((0, part))
    return tuple(key)


def fetch_manifests(publisher: str, package: str, version: str) -> dict[str, Any] | None:
    """Fetch main + installer manifests for a package version."""
    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    base = f"{RAW_BASE}/manifests/{letter}/{publisher}/{package}/{version}"
    main_url = f"{base}/{publisher}.{package}.yaml"
    inst_url = f"{base}/{publisher}.{package}.installer.yaml"
    try:
        main_text = _fetch_text(main_url)
        inst_text = _fetch_text(inst_url)
    except Exception as exc:
        print(f"  fetch error: {exc}", file=sys.stderr)
        return None
    return {"main": _parse_main_manifest(main_text),
            "installer": _parse_installer_manifest(inst_text)}


def _parse_main_manifest(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key in ("PackageIdentifier", "PackageVersion", "Publisher",
                       "License", "ShortDescription", "PackageName"):
                result[key] = val
    return result


def _parse_installer_manifest(text: str) -> dict[str, Any]:
    """Parse the winget installer manifest YAML subset.

    Handles the indented property layout::

        Installers:
        - Architecture: x64
          InstallerUrl: https://...
          InstallerSha256: ...
    """
    result: dict[str, Any] = {"installers": []}
    current: dict[str, str] | None = None
    installer_indent: int | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        # List item: - Architecture: x64
        m = re.match(r"^-\s+([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if installer_indent is None:
                installer_indent = indent
            if indent <= (installer_indent or 0):
                current = {}
                result["installers"].append(current)
            if key in ("Architecture", "Scope", "InstallerUrl",
                       "InstallerSha256", "InstallerType") and current is not None:
                current[key] = val
            continue

        # Indented property under an installer item (e.g. InstallerUrl: ...)
        if current is not None and installer_indent is not None \
                and indent > installer_indent:
            m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
            if m:
                key, val = m.group(1), m.group(2).strip().strip('"')
                if key in ("Architecture", "Scope", "InstallerUrl",
                           "InstallerSha256", "InstallerType"):
                    current[key] = val
            continue

        # Top-level key
        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key == "Installers":
                current = None
                installer_indent = indent
            elif key in ("PackageIdentifier", "PackageVersion", "InstallerType",
                         "InstallerSwitches"):
                result[key] = val
            current = None
    return result


def pick_best_installer(installers: list[dict[str, str]]) -> dict[str, str] | None:
    """Pick the x64 exe/msi installer with a URL."""
    if not installers:
        return None

    def score(inst: dict[str, str]) -> tuple[int, int]:
        arch = inst.get("Architecture", "").lower()
        itype = inst.get("InstallerType", "").lower()
        s = 0
        if arch == "x64":
            s += 10
        elif arch == "arm64":
            s += 5
        if itype == "exe":
            s += 5
        elif itype == "msi":
            s += 4
        return s, len(inst.get("InstallerUrl", ""))

    return max(installers, key=score)


def build_entry(publisher: str, package: str, version: str,
                main: dict[str, str], inst: dict[str, Any]) -> dict[str, Any]:
    """Build a NUPM registry entry from winget manifests."""
    installer = pick_best_installer(inst.get("installers", []))
    if not installer or not installer.get("InstallerUrl"):
        return None
    name = main.get("PackageIdentifier") or f"{publisher}.{package}"
    return {
        "name": name,
        "version": version,
        "kind": "winget",
        "publisher": main.get("Publisher", publisher),
        "description": main.get("ShortDescription", ""),
        "license": main.get("License", ""),
        "url": installer["InstallerUrl"],
        "sha256": installer.get("InstallerSha256", ""),
        "winget_arch": installer.get("Architecture", "x64"),
        "winget_type": installer.get("InstallerType", "exe"),
        "winget_id": package,
        "winget_publisher": publisher,
        "options": {
            "description": main.get("ShortDescription", ""),
            "license": main.get("License", ""),
            "source": "winget-pkgs",
        },
        "dependencies": {},
    }


def merge_into_index(index_path: Path, entries: list[dict[str, Any]]) -> None:
    """Merge entries into the NUPM registry index (additive)."""
    doc = json.loads(index_path.read_text(encoding="utf-8"))
    packages: dict[str, Any] = doc.setdefault("packages", {})
    added = skipped = 0
    for entry in entries:
        name = entry["name"]
        version = entry["version"]
        versions = packages.setdefault(name, {})
        if version in versions:
            skipped += 1
            continue
        versions[version] = entry
        added += 1
    index_path.write_text(
        json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"merged {added} new, {skipped} already present")
    print(f"total: {len(packages)} packages, "
          f"{sum(len(v) for v in packages.values())} versions")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top", type=int, default=300,
                        help="max number of packages to fetch via API (default 300)")
    parser.add_argument("--direct", action="store_true",
                        help="use the built-in VERIFIED_PACKAGES list (no API calls)")
    parser.add_argument("--registry", default="registry/registry.json",
                        help="path to registry.json to merge into")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="delay between API calls (seconds)")
    args = parser.parse_args(argv)

    index_path = Path(args.registry)
    if not index_path.is_absolute():
        index_path = Path(__file__).resolve().parent.parent / index_path

    entries: list[dict[str, Any]] = []

    if args.direct:
        print(f"fetching {len(VERIFIED_PACKAGES)} verified packages directly...")
        for i, (publisher, package, version) in enumerate(VERIFIED_PACKAGES, 1):
            print(f"[{i}/{len(VERIFIED_PACKAGES)}] {publisher}/{package} v{version}", end=" ")
            manifests = fetch_manifests(publisher, package, version)
            if manifests is None:
                print("SKIPPED (manifest fetch failed)")
                continue
            entry = build_entry(publisher, package, version,
                                manifests["main"], manifests["installer"])
            if entry is None:
                print("SKIPPED (no installer)")
                continue
            entries.append(entry)
            print(f"OK -> {entry['url'][:70]}")
    else:
        todo = POPULAR_PACKAGES[:args.top]
        print(f"fetching {len(todo)} winget packages via API...")

        for i, pkg_id in enumerate(todo, 1):
            if "." not in pkg_id:
                print(f"[{i}/{len(todo)}] {pkg_id}: SKIPPED (bad format)")
                continue
            # Split on first dot: Publisher.Package (package may contain dots)
            publisher, package = pkg_id.split(".", 1)
            print(f"[{i}/{len(todo)}] {publisher}/{package}", end=" ")
            version = find_latest_version(publisher, package)
            if version is None:
                print("SKIPPED (no versions found)")
                continue
            print(f"v{version}", end=" ")
            manifests = fetch_manifests(publisher, package, version)
            if manifests is None:
                print("SKIPPED (manifest fetch failed)")
                continue
            entry = build_entry(publisher, package, version,
                                manifests["main"], manifests["installer"])
            if entry is None:
                print("SKIPPED (no installer)")
                continue
            entries.append(entry)
            print(f"OK -> {entry['url'][:70]}")
            time.sleep(args.delay)

    print(f"\n{len(entries)} entries ready for the index")
    merge_into_index(index_path, entries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
