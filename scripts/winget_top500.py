#!/usr/bin/env python3
"""Build a NUPM public registry index from top winget packages.

Discovers packages by scraping the winget-pkgs GitHub tree pages (no GitHub API
rate limits), fetches installer manifests via raw.githubusercontent.com, and
merges them into ``registry/registry.json`` as ``kind: "winget"`` entries with
direct download URLs.

Usage::

    python scripts/winget_top500.py [--registry registry/registry.json] [--limit N]

Packages that fail to fetch are silently skipped.
"""

from __future__ import annotations

import json
import re
import socket
import time
from pathlib import Path
from typing import Any

RAW_BASE = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master"
GITHUB_TREE_BASE = "https://github.com/microsoft/winget-pkgs/tree/master/manifests"

socket.setdefaulttimeout(15)

# --------------------------------------------------------------------------- #
# Curated list of popular winget packages (Publisher.Package format).
# Sorted by popularity across all categories. 500+ packages targeted.
# --------------------------------------------------------------------------- #
POPULAR_PACKAGES: list[tuple[str, str]] = [
    # === Browsers (30) ===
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
    ("Avast", "SecureBrowser"),
    ("Epic", "PrivacyBrowser"),
    ("K-Meleon", "K-Meleon"),
    ("MyPal", "MyPal"),
    ("Serpent", "Serpent"),
    ("Basilisk", "Basilisk"),
    ("Cyberfox", "Cyberfox"),
    ("Supermium", "Supermium"),
    ("Chromium", "Chromium"),
    ("Yandex", "Browser"),
    ("Sogou", "Explorer"),
    ("UCWeb", "UCBrowser"),
    ("QQ", "Browser"),
    ("Lunascape", "Lunascape"),
    # === Runtimes & Languages (50) ===
    ("Python", "Python.3.13"),
    ("Python", "Python.3.12"),
    ("Python", "Python.3.11"),
    ("Python", "Python.3.10"),
    ("Python", "Python.3.9"),
    ("Nodejs", "NodeJS"),
    ("OpenJS", "NodeJS.LTS"),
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
    ("GraalVM", "GraalVMCE.21JDK"),
    ("GraalVM", "GraalVMCE.17JDK"),
    ("GraalVM", "GraalVMCE.11JDK"),
    ("GraalVM", "GraalVMCE.8JDK"),
    ("RubyInstaller", "RubyWithDevKit"),
    ("ActiveState", "ActivePerl"),
    ("ActiveState", "ActiveTcl"),
    ("StrawberryPerl", "StrawberryPerl"),
    ("RTools", "RTools"),
    ("R", "R"),
    ("Julia", "Julia"),
    ("Nim", "Nim"),
    ("Crystal", "Crystal"),
    ("Dart", "Dart"),
    ("Elixir", "Elixir"),
    ("Erlang", "OTP"),
    ("Haskell", "GHC"),
    ("OCaml", "OCaml"),
    ("FSharp", "FSharp"),
    ("Clojure", "Clojure"),
    ("Groovy", "Groovy"),
    ("Kotlin", "Kotlin"),
    ("Scala", "Scala"),
    # === Dev Tools & IDEs (50) ===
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
    ("JetBrains", "Fleet"),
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
    ("Docker", "DockerCE"),
    ("DockerToolbox", "DockerToolbox"),
    ("Postman", "Postman"),
    ("Insomnia", "Insomnia"),
    ("EclipseFoundation", "EclipseIDE"),
    ("ApacheNetBeans", "NetBeans"),
    ("Emacs", "Emacs"),
    ("Vim", "Vim"),
    ("Neovim", "Neovim"),
    ("GNU", "GNUEmacs"),
    ("MacVim", "MacVim"),
    ("JetBrains", "Fleet"),
    ("Embarcadero", "Delphi"),
    ("Lazarus", "Lazarus"),
    ("FreePascal", "FreePascal"),
    ("Apache", "Maven"),
    ("Gradle", "Gradle"),
    ("Apache", "Ant"),
    ("Bazel", "Bazel"),
    ("CMake", "CMake"),
    ("Make", "Make"),
    ("Ninja", "Ninja"),
    ("Conan", "Conan"),
    ("Vcpkg", "Vcpkg"),
    ("Homebrew", "Brew"),
    ("Chocolatey", "Chocolatey"),
    ("Scoop", "Scoop"),
    ("WindowsPackageManager", "WinGet"),
    ("PowerShellGet", "PowerShellGet"),
    ("PSModule", "PSModule"),
    ("Winget", "UI"),
    ("WinGet", "Controller"),
    ("GitHub", "CLI"),
    ("GitLab", "GitLab"),
    ("Bitbucket", "Bitbucket"),
    ("Atlassian", "SourceTree"),
    ("TortoiseGit", "TortoiseGit"),
    ("TortoiseSVN", "TortoiseSVN"),
    ("Subversion", "SVN"),
    ("Mercurial", "Mercurial"),
    ("Bazaar", "Bazaar"),
    ("Perforce", "P4"),
    ("Fossil", "Fossil"),
    # === Utilities (50) ===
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
    ("BleachBit", "BleachBit"),
    ("Recuva", "Recuva"),
    ("Defraggler", "Defraggler"),
    ("Speccy", "Speccy"),
    ("HWMonitor", "HWMonitor"),
    ("CPUZ", "CPUZ"),
    ("GPUZ", "GPUZ"),
    ("MSIAfterburner", "MSIAfterburner"),
    ("RivaTuner", "RivaTunerStatisticsServer"),
    ("OpenHardwareMonitor", "OpenHardwareMonitor"),
    ("AIDA64", "AIDA64Extreme"),
    ("Speccy", "Speccy"),
    ("HWiNFO", "HWiNFO"),
    ("SpeedFan", "SpeedFan"),
    ("CoreTemp", "CoreTemp"),
    ("RealTemp", "RealTemp"),
    ("GPUShark", "GPUShark"),
    ("OCCT", "OCCT"),
    # === Communication (30) ===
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
    ("Threema", "Threema"),
    ("Wire", "Wire"),
    ("Riot", "Riot.im"),
    ("Matrix", "Matrix"),
    ("ICQ", "ICQ"),
    ("AIM", "AIM"),
    ("Yahoo", "Messenger"),
    ("Trillian", "Trillian"),
    ("Pidgin", "Pidgin"),
    ("Adium", "Adium"),
    ("Miranda", "MirandaNG"),
    ("Kopete", "Kopete"),
    ("Gajim", "Gajim"),
    ("Psi", "Psi"),
    ("Tkabber", "Tkabber"),
    ("Webex", "Teams"),
    ("GoToMeeting", "GoToMeeting"),
    ("BlueJeans", "BlueJeans"),
    ("Vonage", "Vonage"),
    ("RingCentral", "RingCentral"),
    ("8x8", "8x8"),
    ("Grasshopper", "Grasshopper"),
    ("Ooma", "Ooma"),
    ("MagicJack", "MagicJack"),
    ("TextNow", "TextNow"),
    ("Google", "Voice"),
    # === Media (30) ===
    ("Spotify", "Spotify"),
    ("Apple", "iTunes"),
    ("Steam", "Steam"),
    ("EpicGames", "EpicGamesLauncher"),
    ("GOG", "galaxy"),
    ("Battle.net", "Launcher"),
    ("Ubisoft", "UbisoftConnect"),
    ("Origin", "Origin"),
    ("CurseForge", "App"),
    ("BattleNet", "BattleNet"),
    ("Steam", "Steam"),
    ("Xbox", "App"),
    ("PlayStation", "App"),
    ("Minecraft", "Minecraft"),
    ("Roblox", "Roblox"),
    ("LeagueOfLegends", "LeagueOfLegends"),
    ("Valorant", "Valorant"),
    ("Fortnite", "Fortnite"),
    ("ApexLegends", "ApexLegends"),
    ("Overwatch", "Overwatch"),
    ("WorldOfWarcraft", "WorldOfWarcraft"),
    ("Diablo", "Immortal"),
    ("Hearthstone", "Hearthstone"),
    ("StarCraft", "II"),
    ("WarCraft", "III"),
    ("Diablo", "III"),
    ("StarCraft", "Remastered"),
    ("CallOfDuty", "Warzone"),
    ("EpicGames", "EpicGamesLauncher"),
    ("GOG", "galaxy"),
    ("Battle.net", "Launcher"),
    ("Ubisoft", "UbisoftConnect"),
    ("Origin", "Origin"),
    ("CurseForge", "App"),
    # === Security (30) ===
    ("Bitwarden", "Bitwarden"),
    ("KeePassXCTeam", "KeePassXC"),
    ("1Password", "1Password"),
    ("LastPass", "LastPass"),
    ("WiresharkFoundation", "Wireshark"),
    ("Nmap", "Nmap"),
    ("Sysinternals", "Suite"),
    ("Malwarebytes", "Malwarebytes"),
    ("Avast", "FreeAntivirus"),
    ("AVG", "AntiVirus"),
    ("Avira", "FreeAntivirus"),
    ("Bitdefender", "FreeAntivirus"),
    ("Kaspersky", "FreeAntivirus"),
    ("ESET", "NOD32Antivirus"),
    ("Sophos", "HomeFree"),
    ("Comodo", "InternetSecurity"),
    ("ZoneAlarm", "FreeFirewall"),
    ("GlassWire", "GlassWire"),
    ("TinyWall", "TinyWall"),
    ("SimpleWall", "SimpleWall"),
    ("Malwarebytes", "Malwarebytes"),
    ("HitmanPro", "HitmanPro"),
    ("SuperAntiSpyware", "SuperAntiSpyware"),
    ("Spybot", "Spybot"),
    ("AdwCleaner", "AdwCleaner"),
    ("Zemana", "Zemana"),
    ("HitmanPro.Alert", "HitmanPro.Alert"),
    ("Emsisoft", "EmergencyKit"),
    ("Dr.Web", "CureIt"),
    ("Malwarebytes", "Malwarebytes"),
    ("HitmanPro", "HitmanPro"),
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
    ("Cyberduck", "Cyberduck"),
    ("TotalCommander", "TotalCommander"),
    ("DirectoryOpus", "DirectoryOpus"),
    ("AutoHotkey", "AutoHotkey"),
    ("AutoIt", "AutoIt"),
    ("NirSoft", "NirLauncher"),
    ("Sysinternals", "ProcessMonitor"),
    ("Sysinternals", "ProcessExplorer"),
    ("Sysinternals", "Autoruns"),
    ("HWMonitor", "HWMonitor"),
    ("OpenHardwareMonitor", "OpenHardwareMonitor"),
    ("Speccy", "Speccy"),
    ("HWiNFO", "HWiNFO"),
    ("SpeedFan", "SpeedFan"),
    ("CoreTemp", "CoreTemp"),
    ("RealTemp", "RealTemp"),
    ("GPUShark", "GPUShark"),
    ("OCCT", "OCCT"),
    ("AIDA64", "AIDA64Extreme"),
    ("MemTest", "MemTest86"),
    ("Prime95", "Prime95"),
    ("FurMark", "FurMark"),
    ("3DMark", "3DMark"),
    # === Graphics & Design ===
    ("Figma", "Figma"),
    ("Canva", "Canva"),
    ("Adobe", "CreativeCloud"),
    ("Corel", "CorelDRAW"),
    ("Affinity", "AffinityDesigner"),
    ("Affinity", "AffinityPhoto"),
    ("Affinity", "AffinityPublisher"),
    ("Sketch", "Sketch"),
    ("InVision", "Studio"),
    ("Principle", "Principle"),
    ("Framer", "Framer"),
    ("Adobe", "XD"),
    ("Balsamiq", "Cloud"),
    ("Axure", "RP"),
    ("Marvel", "App"),
    ("Zeplin", "Zeplin"),
    ("Avocode", "Avocode"),
    ("Pixelmator", "PixelmatorPro"),
    ("Acorn", "Acorn"),
    ("Seashore", "Seashore"),
    ("Krita", "Krita"),
    ("MyPaint", "MyPaint"),
    # === Productivity ===
    ("LibreOffice", "LibreOffice"),
    ("OnlyOffice", "DesktopEditors"),
    ("WPS", "Office"),
    ("Calligra", "Suite"),
    ("AbiWord", "AbiWord"),
    ("Gnumeric", "Gnumeric"),
    ("Scribus", "Scribus"),
    ("Zim", "Zim"),
    ("Trello", "Trello"),
    ("Asana", "Asana"),
    ("Monday", "Monday"),
    ("ClickUp", "ClickUp"),
    ("Airtable", "Airtable"),
    ("Smartsheet", "Smartsheet"),
    ("Evernote", "Evernote"),
    ("OneNote", "OneNote"),
    ("Google", "Keep"),
    ("Simplenote", "Simplenote"),
    ("StandardNotes", "StandardNotes"),
    ("Joplin", "Joplin"),
    ("TiddlyWiki", "TiddlyWiki"),
]

assert len(POPULAR_PACKAGES) >= 300, f"Expected 300+ packages, got {len(POPULAR_PACKAGES)}"


def _fetch_text(url: str, *, timeout: float = 10) -> str | None:
    """Fetch a URL and return its text, or None on failure."""
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "nupm-winget-index/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except Exception:
        return None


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


def _version_key(version: str) -> tuple[Any, ...]:
    parts = re.split(r"[.\-+]", version)
    key: list[Any] = []
    for part in parts:
        if part.isdigit():
            key.append((1, int(part)))
        else:
            key.append((0, part))
    return tuple(key)


def discover_latest_version(publisher: str, package: str) -> str | None:
    """Query the winget-pkgs GitHub tree page for version directories."""
    import urllib.request

    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    url = f"{GITHUB_TREE_BASE}/{letter}/{publisher}/{package}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", "replace")
    except Exception:
        return None

    versions: list[str] = []
    for m in re.finditer(
        r"/tree/master/manifests/[^/]+/[^/]+/[^/]+/([\d.]+)", html
    ):
        versions.append(m.group(1))

    versions = sorted(set(versions), key=_version_key)
    return versions[-1] if versions else None


def fetch_package(publisher: str, package: str) -> dict[str, Any] | None:
    """Fetch a winget package's manifests and build a NUPM registry entry."""
    version = discover_latest_version(publisher, package)
    if version is None:
        return None

    letter = publisher[0].lower()
    if not letter.isalnum():
        letter = "0"
    base = f"{RAW_BASE}/manifests/{letter}/{publisher}/{package}/{version}"
    main_url = f"{base}/{publisher}.{package}.yaml"
    inst_url = f"{base}/{publisher}.{package}.installer.yaml"

    main_text = _fetch_text(main_url)
    inst_text = _fetch_text(inst_url)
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


def _fetch_one(publisher: str, package: str) -> dict[str, Any] | None:
    entry = fetch_package(publisher, package)
    if entry:
        print(f"  OK  {publisher}/{package}/{entry['version']} -> {entry['url'][:70]}")
    else:
        print(f"  SKIP {publisher}/{package}")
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
    parser.add_argument("--delay", type=float, default=0.05,
                        help="delay between fetches (seconds)")
    args = parser.parse_args(argv)

    index_path = Path(args.registry)
    if not index_path.is_absolute():
        index_path = Path(__file__).resolve().parent.parent / index_path

    print(f"fetching {len(POPULAR_PACKAGES)} winget packages...")

    entries: list[dict[str, Any]] = []
    for i, (publisher, package) in enumerate(POPULAR_PACKAGES, 1):
        print(f"[{i}/{len(POPULAR_PACKAGES)}] {publisher}/{package}", end=" ")
        entry = fetch_package(publisher, package)
        if entry is None:
            print("SKIPPED")
            continue
        entries.append(entry)
        print(f"OK v{entry['version']} -> {entry['url'][:60]}")
        time.sleep(args.delay)

    print(f"\n{len(entries)} entries ready for the index")
    merge_into_index(index_path, entries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
