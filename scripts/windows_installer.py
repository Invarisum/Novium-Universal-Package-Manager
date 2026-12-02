#!/usr/bin/env python3
"""Self-installing Windows executable for NUPM.

Built with PyInstaller by ``scripts/build_windows_installer.py``. When frozen,
the NUPM payload and the ``nupm.exe`` / ``novium.exe`` binaries are bundled as
data and copied into per-user locations. Safe to re-run: PATH entries are only
added once.

Usage (when built as an exe)::

    nupm-setup.exe [--dir DIR] [--no-path] [--quiet] [--uninstall]
"""
from __future__ import annotations

import argparse
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

#: Short lines that fit next to a progress bar without wrapping.
_JOKES: tuple[str, ...] = (
    "It's not stuck, it's thoughtfully paced.",
    "Reticulating splines...",
    "Downloading all of the internet, one package at a time.",
    "Dependency hell called. It wants its circle back.",
    "Have you tried turning it off and on again?",
    "The package is fine. You are the bug.",
    "There is no place like 127.0.0.1.",
    "I would tell you a UDP joke, but you might not get it.",
    "npm install --save-procrastination",
    "It works on my machine. Your machine is clearly jealous.",
    "The compiler is never wrong; it is merely explaining the problem.",
    "Your build is like a fine wine: it needs time.",
    "We tested in production. Thoroughly.",
    "404: Common sense not found.",
    "The resolver considered 10,000 versions and chose chaos.",
    "Your cache has seen things.",
    "This fine package was brought to you by the letter F and the number 404.",
    "I ran it locally and it worked. Then I woke up.",
)
_joke_index = [0]


def _heartbeat(label: str, stop: threading.Event, interval: float = 2.0) -> None:
    """Print elapsed time + a cycling joke immediately, then every ``interval`` seconds."""
    started = time.monotonic()
    # Print the first line immediately so even fast operations show a joke.
    joke = _JOKES[_joke_index[0] % len(_JOKES)]
    _joke_index[0] += 1
    sys.stderr.write(f"\r  {label}: 0.0s elapsed  {joke}".ljust(100))
    sys.stderr.flush()
    while not stop.wait(interval):
        elapsed = time.monotonic() - started
        joke = _JOKES[_joke_index[0] % len(_JOKES)]
        _joke_index[0] += 1
        text = f"\r  {label}: {elapsed:.1f}s elapsed  {joke}".ljust(100)
        sys.stderr.write(text)
        sys.stderr.flush()
    sys.stderr.write("\r" + " " * 100 + "\r")
    sys.stderr.flush()


def _urlopen(url: str, timeout: int = 180):
    """Open a URL, falling back to an unverified TLS context on cert errors.

    Bare-metal VMs and corporate images often lack a trusted CA bundle, which
    makes urllib fail with ``CERTIFICATE_VERIFY_FAILED``. Retrying without
    verification keeps the installer usable on those machines.
    """
    try:
        return urllib.request.urlopen(url, timeout=timeout)
    except urllib.error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return urllib.request.urlopen(url, timeout=timeout, context=context)

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "Novium"
PKG_DIR = "NUPM"
BIN_DIR = "bin"

#: Registry key under which NUPM registers so it appears in
#: Settings > Apps > Installed apps (and Control Panel > Programs and Features).
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NUPM"

#: Version kept in sync with pyproject.toml.
SETUP_VERSION = "1.4.0rc15"


def bundle_root() -> Path:
    """Directory holding bundled payload files (PyInstaller or source mode)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def local_appdata() -> Path:
    value = os.environ.get("LOCALAPPDATA")
    if value:
        return Path(value)
    return Path.home() / "AppData" / "Local"


def default_install_dir() -> Path:
    override = os.environ.get("NOVIUM_INSTALL_DIR", "").strip()
    return Path(override) if override else local_appdata() / APP_NAME / PKG_DIR


def default_bin_dir() -> Path:
    override = os.environ.get("NOVIUM_BIN_DIR", "").strip()
    return Path(override) if override else local_appdata() / APP_NAME / BIN_DIR


def _path_entries() -> list[str]:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return [p for p in str(value).split(";") if p.strip()]
    except Exception:
        return list(os.environ.get("PATH", "").split(os.pathsep))


def add_to_path(directory: Path) -> bool:
    """Persist directory in the user PATH; return True when it was added."""
    target = str(directory)
    existing = _path_entries()
    if any(p.rstrip("\\/").lower() == target.rstrip("\\/").lower() for p in existing):
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                              ";".join([target, *existing]))
        return True
    except Exception:
        return False


def add_to_path_global(directory: Path) -> bool:
    """Persist directory in the machine PATH (requires elevation)."""
    target = str(directory)
    try:
        import winreg

        key_path = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path,
                            0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            value, kind = winreg.QueryValueEx(key, "Path")
            parts = [p for p in str(value).split(";") if p.strip()]
            if any(p.rstrip("\\/").lower() == target.rstrip("\\/").lower() for p in parts):
                return False
            winreg.SetValueEx(key, "Path", 0, kind or winreg.REG_EXPAND_SZ,
                              ";".join([target, *parts]))
        return True
    except Exception:
        return False


def fallback_path_dir() -> Path | None:
    """A user-writable directory already on PATH for immediate availability.

    Registry PATH changes only reach *new* processes, and on locked-down VMs
    the write can fail outright. Drop copies somewhere PATH already points so
    `nupm` resolves without opening a new shell.
    """
    entries = [Path(p.strip('"')) for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps",
        Path.home() / ".local" / "bin",
    ]
    for candidate in candidates:
        if not str(candidate):
            continue
        if any(str(e).lower().rstrip("\\/") == str(candidate).lower().rstrip("\\/")
               for e in entries):
            return candidate
    return None


def disable_stale_pip_launcher() -> Path | None:
    """Rename a broken pip `nupm.exe` shim so PATH resolves our launcher."""
    stale = stale_pip_launcher()
    if stale is None:
        return None
    try:
        backup = stale.with_name(stale.name + ".bak")
        stale.rename(backup)
        return backup
    except OSError:
        return None


def enable_profile_scripts() -> bool:
    """Best-effort CurrentUser execution policy fix so shell profiles load."""
    try:
        probe = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-ExecutionPolicy"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if "restricted" in (probe.stdout or "").lower():
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force"],
                capture_output=True, text=True, timeout=15, check=False,
            )
            return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def stale_pip_launcher() -> Path | None:
    """Find a pip console-script `nupm.exe` that is broken or not ours.

    A pip-generated console-script wrapper is tiny (a few KB) and embeds a
    reference to a `*.py` script that may no longer exist. The real Novium
    ``nupm.exe`` is a PyInstaller bundle (~10+ MB). Anything smaller than 1 MB
    sitting next to a Python ``python.exe`` is almost certainly a stale pip
    launcher that will break with ``Fatal error in launcher``.
    """
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(entry.strip('"')) / "nupm.exe"
        if not candidate.is_file() or candidate.parent.name.lower() != "scripts":
            continue
        # A real Novium nupm.exe is a multi-MB PyInstaller binary. Anything
        # smaller is a stub/wrapper that will fail to launch.
        try:
            size = candidate.stat().st_size
        except OSError:
            continue
        if size < 1_000_000:
            return candidate
    return None


def ensure_command_visible(bin_dir: Path, quiet: bool) -> bool:
    """Copy launchers to an existing PATH directory when bin_dir isn't visible."""
    stale = stale_pip_launcher()
    if stale is not None and not quiet:
        print(f"nupm setup: stale pip launcher detected at {stale}", file=sys.stderr)
        print("nupm setup: restore that Python or run this installer with --force",
              file=sys.stderr)
    current = [p.strip('"').lower().rstrip("\\/")
               for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
    if str(bin_dir).lower().rstrip("\\/") in current:
        return True
    target = fallback_path_dir()
    if target is None:
        if not quiet:
            print(f"nupm: open a new terminal, or add {bin_dir} to your PATH", file=sys.stderr)
        return False
    try:
        target.mkdir(parents=True, exist_ok=True)
        copied = 0
        for source in bin_dir.iterdir():
            if source.is_file() and source.name.startswith(("nupm", "novium")):
                shutil.copy2(source, target / source.name)
                copied += 1
        if copied and not quiet:
            print(f"nupm: launchers also installed to {target} (already on PATH)")
        return copied > 0
    except OSError:
        return False


def remove_from_path(directory: Path) -> None:
    target = str(directory).rstrip("\\/").lower()
    remaining = [p for p in _path_entries() if p.rstrip("\\/").lower() != target]
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                              ";".join(remaining))
    except Exception:
        pass


def register_uninstall_entry(install_dir: Path, bin_dir: Path, scope: str = "user") -> bool:
    """Register NUPM in Add/Remove Programs (Settings > Apps > Installed apps).

    Writes to HKCU (per-user) or HKLM (machine-wide) so Windows shows NUPM
    with an uninstall entry. The uninstall command points at a copy of the
    setup EXE we place next to the other launchers.
    """
    try:
        import winreg
    except ImportError:
        return False

    hive = winreg.HKEY_LOCAL_MACHINE if scope == "global" else winreg.HKEY_CURRENT_USER
    try:
        key = winreg.CreateKey(hive, UNINSTALL_KEY)
    except OSError:
        return False

    try:
        # Place a copy of the setup EXE next to the launchers so UninstallString
        # keeps working even if the user moves or deletes the original download.
        setup_src = Path(sys.executable)
        setup_dst = bin_dir / "nupm-setup.exe"
        if setup_src.is_file() and setup_src.resolve() != setup_dst.resolve():
            try:
                shutil.copy2(setup_src, setup_dst)
            except OSError:
                setup_dst = setup_src
        else:
            setup_dst = setup_src

        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Novium Universal Package Manager")
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, SETUP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Novium Core Engineering")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ,
                          f'"{setup_dst}" --uninstall')
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(bin_dir / "nupm.exe"))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, 0)
        return True
    except OSError:
        return False
    finally:
        winreg.CloseKey(key)


def remove_uninstall_entry(scope: str = "user") -> bool:
    """Remove NUPM from Add/Remove Programs."""
    try:
        import winreg
    except ImportError:
        return False

    hive = winreg.HKEY_LOCAL_MACHINE if scope == "global" else winreg.HKEY_CURRENT_USER
    try:
        winreg.DeleteKey(hive, UNINSTALL_KEY)
        return True
    except OSError:
        return False


def provision_python(install_dir: Path, quiet: bool) -> str:
    """Return an absolute python.exe path, provisioning a private copy if needed.

    A build can embed the official embeddable runtime under ``payload/python``;
    otherwise an existing interpreter is used, or (with approval) the embeddable
    runtime is downloaded next to the installation and used by the launchers.
    """
    bundled = bundle_root() / "payload" / "python" / "python.exe"
    if bundled.is_file():
        target = install_dir / "Python"
        if not (target / "python.exe").is_file():
            shutil.copytree(bundled.parent, target, dirs_exist_ok=True)
        return str(target / "python.exe")

    # `py` launcher can pin an exact version even when no bare `python` is on PATH.
    if shutil.which("py"):
        try:
            import subprocess as _subprocess
            _proc = _subprocess.run(
                ["py", "-3", "-c", "import sys; print(sys.executable)"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            if _proc.returncode == 0 and _proc.stdout.strip():
                return _proc.stdout.strip()
        except (OSError, _subprocess.SubprocessError):
            pass

    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            return found

    # Fallback: Python may be installed but not on PATH. Check common locations.
    local_app = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    common_paths = [
        Path(local_app) / "Programs" / "Python" / "Python313" / "python.exe",
        Path(local_app) / "Programs" / "Python" / "Python312" / "python.exe",
        Path(local_app) / "Programs" / "Python" / "Python311" / "python.exe",
        Path(local_app) / "Programs" / "Python" / "Python310" / "python.exe",
        Path(program_files) / "Python313" / "python.exe",
        Path(program_files) / "Python312" / "python.exe",
        Path(program_files) / "Python311" / "python.exe",
        Path(program_files) / "Python310" / "python.exe",
    ]
    for path in common_paths:
        if path.is_file():
            return str(path)

    version = os.environ.get("NOVIUM_PYTHON_VERSION", "3.13.17").strip()
    url = f"https://www.python.org/ftp/python/{version}/python-{version}-embed-amd64.zip"
    approve = True
    if not quiet and sys.stdin.isatty():
        try:
            answer = input(f"nupm setup: Python is missing. Download a private Python {version}? [Y/n]: ")
            approve = answer.strip().lower() in ("", "y", "yes")
        except (EOFError, KeyboardInterrupt):
            approve = False
    if not approve:
        return ""

    target = install_dir / "Python"
    try:
        if not quiet:
            print(f"nupm setup: downloading private Python {version} ...")
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
            tmp = Path(handle.name)
        stop = threading.Event()
        hb = None
        if not quiet:
            hb = threading.Thread(
                target=_heartbeat, args=(f"downloading Python {version}", stop),
                daemon=True, name="nupm-python-download",
            )
            hb.start()
        try:
            with _urlopen(url, timeout=180) as response, tmp.open("wb") as out:
                shutil.copyfileobj(response, out)
            with zipfile.ZipFile(tmp) as archive:
                archive.extractall(target)
        finally:
            stop.set()
            if hb is not None:
                hb.join(timeout=1.0)
            tmp.unlink(missing_ok=True)
        exe = target / "python.exe"
        return str(exe) if exe.is_file() else ""
    except (OSError, urllib.error.URLError, zipfile.BadZipFile) as exc:
        if not quiet:
            print(f"nupm setup: could not provision Python: {exc}", file=sys.stderr)
        return ""


def install(install_dir: Path, bin_dir: Path, manage_path: bool, quiet: bool,
            scope: str = "user", force: bool = False) -> int:
    root = bundle_root()
    payload = root / "payload"
    if not payload.is_dir():
        print("nupm setup: bundled payload is missing", file=sys.stderr)
        return 1

    # Always clean up stale pip launchers on PATH, even without --force.
    # A broken Scripts\nupm.exe shadows our real launcher and makes every
    # ``nupm`` command fail with ``Fatal error in launcher``.
    stale = disable_stale_pip_launcher()
    if stale is not None and not quiet:
        print(f"nupm setup: disabled stale pip launcher -> {stale}")

    if force:
        for directory in (install_dir, bin_dir):
            if directory.exists():
                print(f"nupm setup: force: removing previous installation at {directory}")
                shutil.rmtree(directory, ignore_errors=True)
    install_dir.mkdir(parents=True, exist_ok=True)
    python_exe = provision_python(install_dir, quiet)

    # Heartbeat so the copy/pack step never looks frozen on a blank PC.
    stop = threading.Event()
    hb = None
    if not quiet:
        hb = threading.Thread(target=_heartbeat, args=("copying NUPM payload", stop),
                              daemon=True, name="nupm-setup-heartbeat")
        hb.start()
    try:
        shutil.copytree(payload, install_dir, dirs_exist_ok=True)
    finally:
        stop.set()
        if hb is not None:
            hb.join(timeout=1.0)
    bin_dir.mkdir(parents=True, exist_ok=True)
    # The fast client is bundled inside nupm-setup.exe; a locally built copy is
    # only a development fallback.
    bundled_fast = root / "bin" / "nupm-fast.exe"
    built_fast = ROOT / "dist" / "windows" / "nupm-fast.exe"
    fast_source = bundled_fast if bundled_fast.is_file() else built_fast
    if fast_source.is_file():
        shutil.copy2(fast_source, bin_dir / "nupm-fast.exe")

    for name, entry in (("nupm", "novium-upm.py"), ("novium", "novium.py")):
        source = root / "bin" / f"{name}.exe"
        exe = bin_dir / f"{name}.exe"
        if source.is_file():
            shutil.copy2(source, exe)
        # The frozen EXE needs no Python. Only fall back to a source shim when
        # the EXE is genuinely absent; that fallback probes py/python3/python
        # instead of relying on a file association (a fresh PC has neither).
        if exe.is_file():
            cmd = f'@echo off\r\n"{exe}" %*\r\nexit /b %ERRORLEVEL%\r\n'
            ps = f'& "{exe}" @args\r\nexit $LASTEXITCODE\r\n'
        else:
            script = install_dir / entry
            if python_exe:
                # Absolute path from a bundled/provisioned interpreter: never
                # rely on a bare `python` being on PATH later.
                fast = bin_dir / "nupm-fast.exe"
                fast_block = ""
                if fast.is_file():
                    fast_block = (
                        'if exist "%~dp0nupm-fast.exe" (\r\n'
                        '  "%~dp0nupm-fast.exe" %*\r\n'
                        '  if errorlevel 3 goto python\r\n'
                        '  exit /b %ERRORLEVEL%\r\n'
                        ')\r\n'
                    )
                cmd = ('@echo off\r\n' + fast_block + ':python\r\n'
                       f'"{python_exe}" "{script}" %*\r\n'
                       'exit /b %ERRORLEVEL%\r\n')
                ps = (f'& "{python_exe}" "{script}" @args\r\n'
                      'exit $LASTEXITCODE\r\n')
            else:
                cmd = (
                    "@echo off\r\n"
                    "set PY=\r\n"
                    "for %%P in (py python3 python) do if \"%PY%\"==\"\" (where %%P >nul 2>&1 && set PY=%%P)\r\n"
                    'if "%PY%"=="" goto nopy\r\n'
                    'if /I "%PY%"=="py" goto usepy\r\n'
                    f'"%PY%" "{script}" %*\r\nexit /b %ERRORLEVEL%\r\n'
                    ":usepy\r\n"
                    f'py -3 "{script}" %*\r\nexit /b %ERRORLEVEL%\r\n'
                    ":nopy\r\n"
                    "echo nupm: Python 3.10+ not found\r\nexit /b 127\r\n"
                )
                ps = (
                    "$py = $null\r\n"
                    "foreach ($c in @('py','python3','python')) { "
                    "if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break } }\r\n"
                    "if (-not $py) { Write-Error 'nupm: Python 3.10+ not found'; exit 127 }\r\n"
                    f'& $py "{script}" @args\r\nexit $LASTEXITCODE\r\n'
                )
        (bin_dir / f"{name}.cmd").write_text(cmd, encoding="utf-8")
        (bin_dir / f"{name}.ps1").write_text(ps, encoding="utf-8")

    if manage_path:
        added = add_to_path_global(bin_dir) if scope == "global" else add_to_path(bin_dir)
        if added:
            print(f"nupm setup: added {bin_dir} to your {'machine' if scope == 'global' else 'user'} PATH")
        else:
            print("nupm setup: PATH already configured")
    ensure_command_visible(bin_dir, quiet)

    # Always verify: a broken install must never be reported as successful.
    launcher = bin_dir / "nupm.cmd"
    if not launcher.is_file():
        print("nupm setup: launcher was not created", file=sys.stderr)
        return 1
    try:
        result = subprocess.run([str(launcher), "--version"],
                                capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            print("nupm setup: smoke test failed", file=sys.stderr)
            return 1
        if not quiet:
            print(f"nupm setup: {result.stdout.strip()}")
    except Exception as exc:
        print(f"nupm setup: smoke test failed: {exc}", file=sys.stderr)
        return 1

    # PowerShell registration: install the managed profile snippet so `nupm`
    # resolves inside PowerShell even when execution policy blocks .ps1 files.
    if enable_profile_scripts() and not quiet:
        print("nupm setup: execution policy set to RemoteSigned (CurrentUser)")
    launcher = bin_dir / "nupm.cmd"
    if launcher.is_file():
        try:
            # "installed PATH shims" mode only: source-checkout mode would put a
            # bare `python` call in the profile, which fails on a blank PC.
            for shell_name in ("powershell", "pwsh"):
                subprocess.run([str(launcher), "shell", "init", shell_name, "--install"],
                               capture_output=True, text=True, timeout=30, check=False)
        except Exception:
            pass

    # Register in Add/Remove Programs so NUPM shows up in Settings > Apps.
    register_uninstall_entry(install_dir, bin_dir, scope=scope)

    # Warm the persistent server so later commands are fast immediately.
    subprocess.run([str(bin_dir / "nupm.cmd"), "daemon", "start"],
                   capture_output=True, text=True, timeout=20, check=False)

    if not quiet:
        print(f"nupm setup: installed to {install_dir}")
        print("Open a new terminal, then run these essentials:")
        print("  nupm --version              # verify NUPM")
        print("  nupm doctor                 # check tools, PATH and shell integration")
        print("  nupm i python 3.13.2        # install a pinned tool")
        print("  nupm setup --dry-run        # preview missing dependencies")
        print("  nupm help all               # every command")
    return 0


def uninstall(install_dir: Path, bin_dir: Path, quiet: bool,
              scope: str = "user") -> int:
    remove_from_path(bin_dir)
    remove_uninstall_entry(scope=scope)
    for directory in (bin_dir, install_dir):
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
    if not quiet:
        print("nupm setup: uninstalled")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install NUPM on Windows",
                                     prefix_chars="-/")
    parser.add_argument("--dir", default="", help="Installation directory")
    parser.add_argument("--bin-dir", default="", help="Launcher directory")
    parser.add_argument("--no-path", action="store_true", help="Do not modify PATH")
    parser.add_argument("--global", dest="global_scope", action="store_true",
                        help="Install machine-wide (requires elevation)")
    parser.add_argument("--uninstall", action="store_true", help="Remove NUPM")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--force", action="store_true",
                        help="Overwrite/remove a previous installation without asking")
    parser.add_argument("/force", dest="legacy_force", action="store_true",
                        help=argparse.SUPPRESS)
    # nupm self-update historically invoked the setup EXE with Windows-style
    # switches. Accept them so both entry points stay interchangeable.
    parser.add_argument("/install", dest="legacy_install", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("/quiet", dest="legacy_quiet", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("/norestart", dest="legacy_restart", action="store_true",
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.global_scope:
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        if not args.dir and not os.environ.get("NOVIUM_INSTALL_DIR"):
            args.dir = str(program_data / "Novium" / "NUPM")
        if not args.bin_dir and not os.environ.get("NOVIUM_BIN_DIR"):
            args.bin_dir = str(program_data / "Novium" / "bin")
    install_dir = Path(args.dir).resolve() if args.dir else default_install_dir()
    bin_dir = Path(args.bin_dir).resolve() if args.bin_dir else default_bin_dir()
    quiet = bool(args.quiet or args.legacy_quiet)
    force = bool(args.force or args.legacy_force
                 or os.environ.get("NOVIUM_FORCE", "").strip().lower()
                 in ("1", "true", "yes", "on"))
    if args.uninstall:
        return uninstall(install_dir, bin_dir, quiet,
                         scope="global" if args.global_scope else "user")
    rc = install(install_dir, bin_dir, not args.no_path, quiet,
                 scope="global" if args.global_scope else "user", force=force)
    # A double-clicked setup EXE closes its console immediately on exit; hold it
    # open so the messages above can actually be read. Automation passes --quiet.
    if not quiet and rc == 0 and sys.stdin.isatty():
        try:
            input("nupm setup: press Enter to close this window")
        except (EOFError, KeyboardInterrupt):
            pass
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
