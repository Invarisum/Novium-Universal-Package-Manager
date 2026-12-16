#!/usr/bin/env python3
"""Fetch winget packages in parallel using concurrent.futures."""

from __future__ import annotations

import json
import re
import socket
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

RAW_BASE = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master"

socket.setdefaulttimeout(15)

# Target packages to add to the registry
TARGETS: list[tuple[str, str]] = [
    # Browsers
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
    # Runtimes
    ("Python", "Python.3.13"),
    ("Python", "Python.3.12"),
    ("Python", "Python.3.11"),
    ("Nodejs", "NodeJS"),
    ("OracleCorp", "Java21JDK"),
    ("OracleCorp", "Java17JDK"),
    ("OracleCorp", "Java8JDK"),
    ("RubyInstallerTeam", "Ruby"),
    ("GoLang", "Go"),
    ("Rustlang", "Rust"),
    ("Dotnet", "Dotnet"),
    ("Dotnet", "Dotnet.SDK"),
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
    ("GraalVM", "GraalVMCE.21JDK"),
    ("GraalVM", "GraalVMCE.17JDK"),
    # Dev Tools
    ("Microsoft", "VisualStudioCode"),
    ("JetBrains", "IntelliJIDEA.Community"),
    ("JetBrains", "PyCharm.Community"),
    ("JetBrains", "WebStorm"),
    ("JetBrains", "CLion"),
    ("JetBrains", "GoLand"),
    ("JetBrains", "Rider"),
    ("JetBrains", "DataGrip"),
    ("JetBrains", "RubyMine"),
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
    # Utilities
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
    # Communication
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
    # Media
    ("Spotify", "Spotify"),
    ("Apple", "iTunes"),
    ("Steam", "Steam"),
    ("EpicGames", "EpicGamesLauncher"),
    ("GOG", "galaxy"),
    ("Battle.net", "Launcher"),
    ("Ubisoft", "UbisoftConnect"),
    ("Origin", "Origin"),
    ("CurseForge", "App"),
    # Security
    ("Bitwarden", "Bitwarden"),
    ("KeePassXCTeam", "KeePassXC"),
    ("1Password", "1Password"),
    ("LastPass", "LastPass"),
    ("WiresharkFoundation", "Wireshark"),
    ("Nmap", "Nmap"),
    ("Sysinternals", "Suite"),
]


def _fetch_text(url: str, *, timeout: float = 10) -> str | None:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except Exception:
        return None


def _parse_installer_manifest(text: str) -> dict[str, Any]:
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
    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    base = f"{RAW_BASE}/manifests/{letter}/{publisher}/{package}"
    versions_to_try = [
        "1.0.0", "2.0.0", "3.0.0", "10.0.0", "20.0.0",
        "2024.0.0", "2024.1.0", "2024.2.0", "2024.3.0",
        "2023.0.0", "2023.1.0", "2023.2.0",
        "1.0", "2.0", "3.0", "10.0", "20.0",
    ]
    for version in versions_to_try:
        main_url = f"{base}/{version}/{publisher}.{package}.yaml"
        inst_url = f"{base}/{version}/{publisher}.{package}.installer.yaml"

        main_text = _fetch_text(main_url)
        inst_text = _fetch_text(inst_url)
        if main_text is None or inst_text is None:
            continue

        main = _parse_main_manifest(main_text)
        inst = _parse_installer_manifest(inst_text)
        installer = _pick_best_installer(inst.get("installers", []))
        if not installer or not installer.get("InstallerUrl"):
            continue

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

    return None


def _fetch_one(publisher: str, package: str) -> dict[str, Any] | None:
    entry = fetch_package(publisher, package)
    if entry:
        print("  OK  %s/%s@%s -> %s" % (
            publisher, package, entry["version"],
            entry["url"][:70]))
    else:
        print("  SKIP %s/%s" % (publisher, package))
    return entry


def merge_into_index(index_path: Path, entries: list[dict[str, Any]]) -> None:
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
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default="registry/registry.json",
                        help="path to registry.json to merge into")
    parser.add_argument("--jobs", type=int, default=20,
                        help="parallel fetch jobs (default 20)")
    args = parser.parse_args(argv)

    index_path = Path(args.registry)
    if not index_path.is_absolute():
        index_path = Path(__file__).resolve().parent.parent / index_path

    print(f"fetching {len(TARGETS)} winget packages with {args.jobs} workers...")

    entries: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        future_to_pkg = {
            pool.submit(fetch_package, publisher, package): (publisher, package)
            for publisher, package in TARGETS
        }
        for future in as_completed(future_to_pkg):
            entry = future.result()
            if entry:
                entries.append(entry)

    print(f"\n{len(entries)} entries ready for the index")
    merge_into_index(index_path, entries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
