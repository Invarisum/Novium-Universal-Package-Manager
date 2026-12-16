#!/usr/bin/env python3
"""Build a NUPM public registry index from top winget packages.

Uses the GitHub API to discover version directories for each winget-pkgs
package, then fetches installer manifests via raw.githubusercontent.com.
Merges results into ``registry/registry.json`` as ``kind: "winget"`` entries.

Usage::

    python scripts/winget_top500.py [--registry registry/registry.json]

Packages that fail to fetch are silently skipped.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import socket
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = "https://api.github.com/repos/microsoft/winget-pkgs"
RAW_BASE = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master"

# Socket-level default timeout so no single fetch can hang the whole script.
socket.setdefaulttimeout(15)

# --------------------------------------------------------------------------- #
# Curated list of popular winget packages (Publisher.Package format).
# ~500 popular Windows applications across all categories.
# --------------------------------------------------------------------------- #
POPULAR_PACKAGES: list[tuple[str, str]] = [
    # === Browsers ===
    ("Google", "Chrome"),
    ("Mozilla", "Firefox"),
    ("Microsoft", "Edge"),
    ("BraveSoftware", "BraveBrowser"),
    ("Opera", "Opera"),
    ("Apple", "Safari"),
    ("Vivaldi", "Vivaldi"),
    ("Waterfox", "Waterfox"),
    ("PaleMoon", "PaleMoon"),
    ("IridiumBrowser", "IridiumBrowser"),
    ("UngoogledChromium", "UngoogledChromium"),
    ("Slimjet", "Slimjet"),
    ("CentBrowser", "CentBrowser"),
    ("TorProject", "TorBrowser"),
    ("Comodo", "Dragon"),
    ("Maxthon", "Maxthon"),
    # === Runtimes & Languages ===
    ("Python", "Python.3.13"),
    ("Python", "Python.3.12"),
    ("Python", "Python.3.11"),
    ("Python", "Python.3.10"),
    ("Nodejs", "NodeJS"),
    ("OpenJS", "NodeJS"),
    ("OracleCorp", "Java21JDK"),
    ("OracleCorp", "Java17JDK"),
    ("OracleCorp", "Java8JDK"),
    ("RubyInstallerTeam", "Ruby"),
    ("GoLang", "Go"),
    ("Rustlang", "Rust"),
    ("Dotnet", "Dotnet"),
    ("Dotnet", "Dotnet.SDK"),
    ("Dotnet", "Dotnet.Runtime"),
    ("PHP", "PHP"),
    ("Perl", "Perl"),
    ("Lua", "Lua"),
    ("JuliaLang", "Julia"),
    ("EclipseAdoptium", "Temurin.21JDK"),
    ("EclipseAdoptium", "Temurin.17JDK"),
    ("EclipseAdoptium", "Temurin.8JDK"),
    ("Zulu", "Zulu21JDK"),
    ("Zulu", "Zulu17JDK"),
    ("Zulu", "Zulu8JDK"),
    ("LibericaJDK", "LibericaJDK21JDK"),
    ("LibericaJDK", "LibericaJDK17JDK"),
    ("LibericaJDK", "LibericaJDK8JDK"),
    # === Dev Tools & IDEs ===
    ("Microsoft", "VisualStudioCode"),
    ("JetBrains", "IntelliJIDEA.Community"),
    ("JetBrains", "IntelliJIDEA.Ultimate"),
    ("JetBrains", "PyCharm.Community"),
    ("JetBrains", "PyCharm.Professional"),
    ("JetBrains", "WebStorm"),
    ("JetBrains", "CLion"),
    ("JetBrains", "GoLand"),
    ("JetBrains", "Rider"),
    ("JetBrains", "DataGrip"),
    ("JetBrains", "RubyMine"),
    ("JetBrains", "AppCode"),
    ("JetBrains", "PhpStorm"),
    ("JetBrains", "RustRover"),
    ("JetBrains", "Toolbox"),
    ("SublimeHQ", "SublimeText.4"),
    ("Notepad++", "Notepad++"),
    ("Git", "Git"),
    ("GitHub", "GitHubDesktop"),
    ("GitHub", "cli"),
    ("AzureCLI", "AzureCLI"),
    ("AmazonWebServices", "AWSCLI"),
    ("GoogleCloud", "SDK"),
    ("HashiCorp", "Terraform"),
    ("HashiCorp", "Vagrant"),
    ("HashiCorp", "Packer"),
    ("HashiCorp", "Consul"),
    ("HashiCorp", "Vault"),
    ("Docker", "DockerDesktop"),
    ("Postman", "Postman"),
    ("Insomnia", "Insomnia"),
    ("EclipseFoundation", "EclipseIDE"),
    ("ApacheNetBeans", "NetBeans"),
    ("Emacs", "Emacs"),
    ("Vim", "Vim"),
    ("Neovim", "Neovim"),
    ("GNU", "GNUEmacs"),
    ("MacVim", "MacVim"),
    # === Utilities ===
    ("7zip", "7zip"),
    ("PeaZip", "PeaZip"),
    ("WinRAR", "WinRAR"),
    ("VLC", "VLC"),
    ("obsproject", "OBSStudio"),
    ("Audacity", "Audacity"),
    ("HandBrake", "HandBrake"),
    ("FFmpeg", "FFmpeg"),
    ("ImageMagick", "ImageMagick"),
    ("GIMP", "GIMP"),
    ("Inkscape", "Inkscape"),
    ("BlenderFoundation", "Blender"),
    ("Paint.NET", "Paint.NET"),
    ("XnViewMP", "XnViewMP"),
    ("IrfanView", "IrfanView"),
    ("LibreOffice", "LibreOffice"),
    ("OnlyOffice", "DesktopEditors"),
    ("Adobe", "Acrobat.Reader"),
    ("SumatraPDF", "SumatraPDF"),
    ("Foxit", "FoxitReader"),
    ("Everything", "Everything"),
    ("Listary", "Listary"),
    ("PowerToys", "PowerToys"),
    ("Microsoft", "PowerToys"),
    ("Sysinternals", "Suite"),
    ("CCleaner", "CCleaner"),
    ("Revo", "Uninstaller"),
    ("ProcessExplorer", "ProcessExplorer"),
    ("Autoruns", "Autoruns"),
    ("CPUID", "CPUZ"),
    ("CPUID", "GPUZ"),
    ("CrystalDiskInfo", "CrystalDiskInfo"),
    ("WizTree", "WizTree"),
    ("TreeSize", "Free"),
    # === Communication ===
    ("Discord", "Discord"),
    ("SlackTechnologies", "Slack"),
    ("Zoom", "Zoom"),
    ("Microsoft", "Teams"),
    ("WhatsApp", "WhatsApp"),
    ("Signal", "Signal"),
    ("Telegram", "Desktop"),
    ("Skype", "Skype"),
    ("Element", "Element"),
    ("Mattermost", "Desktop"),
    # === Media ===
    ("Spotify", "Spotify"),
    ("Apple", "iTunes"),
    ("Steam", "Steam"),
    ("EpicGames", "EpicGamesLauncher"),
    ("GOG", "galaxy"),
    ("Battle.net", "Launcher"),
    ("Ubisoft", "UbisoftConnect"),
    ("Origin", "Origin"),
    ("CurseForge", "App"),
    # === Security ===
    ("Bitwarden", "Bitwarden"),
    ("KeePassXCTeam", "KeePassXC"),
    ("1Password", "1Password"),
    ("LastPass", "LastPass"),
    ("WiresharkFoundation", "Wireshark"),
    ("Nmap", "Nmap"),
    ("Sysinternals", "Suite"),
    # === System Tools ===
    ("Microsoft", "WindowsTerminal"),
    ("PowerShell", "PowerShell"),
    ("Conemu", "Conemu"),
    ("Alacritty", "Alacritty"),
    ("WezWezTerm", "WezTerm"),
    ("MobaXterm", "MobaXterm"),
    ("PuTTY", "PuTTY"),
    ("KiTTY", "KiTTY"),
    ("FileZilla", "FileZilla"),
    ("WinSCP", "WinSCP"),
    # === Graphics & Design ===
    ("Figma", "Figma"),
    ("Canva", "Canva"),
    ("Adobe", "CreativeCloud"),
    ("Corel", "CorelDRAW"),
    ("Affinity", "AffinityDesigner"),
    ("Affinity", "AffinityPhoto"),
    ("Affinity", "AffinityPublisher"),
    # === Additional Dev Tools ===
    ("Eclipse", "Adoptium"),
    ("JetBrains", "WebStorm"),
    ("JetBrains", "PhpStorm"),
    ("JetBrains", "RubyMine"),
    ("JetBrains", "GoLand"),
    ("JetBrains", "CLion"),
    ("JetBrains", "DataGrip"),
    ("JetBrains", "RustRover"),
    # === More Browsers ===
    ("Maxthon", "Maxthon"),
    ("TorProject", "TorBrowser"),
    # === More Utilities ===
    ("Fences", "Fences"),
    ("ImgBurn", "ImgBurn"),
    ("VideoLAN", "VLC"),
]


def _api_get(url: str, *, timeout: float = 15) -> Any | None:
    """GET a GitHub API URL and return parsed JSON, or None on failure."""
    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _raw_get(url: str, *, timeout: float = 15) -> str | None:
    """Fetch a raw.githubusercontent.com URL and return text, or None."""
    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except Exception:
        return None


def discover_latest_version(publisher: str, package: str) -> str | None:
    """Query winget-pkgs API for version directories; return the latest."""
    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    url = f"{API_BASE}/contents/manifests/{letter}/{publisher}/{package}"
    entries = _api_get(url)
    if not isinstance(entries, list):
        return None
    versions = [e["name"] for e in entries if e.get("type") == "dir"]
    if not versions:
        return None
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


def _parse_installer_manifest(text: str) -> dict[str, Any]:
    """Parse winget installer manifest YAML subset (stdlib-only)."""
    result: dict[str, Any] = {"installers": []}
    current: dict[str, str] | None = None
    installer_indent: int | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        m = re.match(r"^-\s+([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if installer_indent is None:
                installer_indent = indent
            if indent <= installer_indent:
                current = {}
                result["installers"].append(current)
            if key in ("Architecture", "Scope", "InstallerUrl",
                       "InstallerSha256", "InstallerType") and current is not None:
                current[key] = val
            continue

        if current is not None and installer_indent is not None \
                and indent > installer_indent:
            m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
            if m:
                key, val = m.group(1), m.group(2).strip().strip('"')
                if key in ("Architecture", "Scope", "InstallerUrl",
                           "InstallerSha256", "InstallerType"):
                    current[key] = val
            continue

        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key == "Installers":
                current = None
                installer_indent = indent
            current = None
    return result


def _parse_main_manifest(text: str) -> dict[str, str]:
    """Parse winget main manifest YAML subset (stdlib-only)."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"')
            if key in ("PackageIdentifier", "PackageVersion", "Publisher",
                       "License", "ShortDescription"):
                result[key] = val
    return result


def _pick_best_installer(installers: list[dict[str, str]]) -> dict[str, str] | None:
    """Pick x64 exe/msi installer with a URL."""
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


def fetch_package(publisher: str, package: str) -> dict[str, Any] | None:
    """Fetch a winget package's manifests and build a NUPM registry entry."""
    version = discover_latest_version(publisher, package)
    if version is None:
        return None

    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    base = f"{RAW_BASE}/manifests/{letter}/{publisher}/{package}/{version}"
    main_url = base + f"/{publisher}.{package}.yaml"
    inst_url = base + f"/{publisher}.{package}.installer.yaml"

    main_text = _raw_get(main_url)
    inst_text = _raw_get(inst_url)
    if main_text is None or inst_text is None:
        return None

    main = _parse_main_manifest(main_text)
    inst = _parse_installer_manifest(inst_text)
    installer = _pick_best_installer(inst.get("installers", []))
    if not installer or not installer.get("InstallerUrl"):
        return None

    name = main.get("PackageIdentifier") or f"{publisher}.{package}"
    ver = main.get("PackageVersion") or version
    return {
        "name": name,
        "version": ver,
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


def _fetch_one(pkg: tuple[str, str]) -> dict[str, Any] | None:
    """Fetch a single package; returns entry or None."""
    publisher, package = pkg
    entry = fetch_package(publisher, package)
    if entry:
        print("  OK  {}/{}/{} -> {}".format(
            publisher, package, entry["version"],
            entry["url"][:70]))
    else:
        print(f"  SKIP {publisher}/{package}")
    return entry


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
    print(f"total: {len(packages)} packages, {sum(len(v) for v in packages.values())} versions")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default="registry/registry.json",
                        help="path to registry.json to merge into")
    parser.add_argument("--jobs", type=int, default=6,
                        help="parallel fetch jobs (default 6)")
    args = parser.parse_args(argv)

    index_path = Path(args.registry)
    if not index_path.is_absolute():
        index_path = Path(__file__).resolve().parent.parent / index_path

    print(f"discovering versions for {len(POPULAR_PACKAGES)} winget packages...")

    entries: list[dict[str, Any]] = []
    completed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        future_to_pkg = {
            pool.submit(_fetch_one, pkg): pkg for pkg in POPULAR_PACKAGES
        }
        for future in concurrent.futures.as_completed(future_to_pkg):
            entry = future.result()
            completed += 1
            if entry:
                entries.append(entry)
            if completed % 25 == 0 or completed == len(POPULAR_PACKAGES):
                print(f"progress: {completed}/{len(POPULAR_PACKAGES)} fetched, {len(entries)} succeeded")

    print(f"\n{len(entries)} entries ready for the index")
    merge_into_index(index_path, entries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
