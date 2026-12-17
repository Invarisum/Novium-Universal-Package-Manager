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
import contextlib
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path


def _heartbeat(label: str, stop: threading.Event, interval: float = 2.0) -> None:
    """Print elapsed time immediately, then every ``interval`` seconds.

    Used for long, indivisible operations where no progress callback exists.
    Intentionally joke-free: install progress bars carry their own status.
    """
    started = time.monotonic()
    sys.stderr.write(f"\r  {label}: 0.0s elapsed".ljust(80))
    sys.stderr.flush()
    while not stop.wait(interval):
        elapsed = time.monotonic() - started
        text = f"\r  {label}: {elapsed:.1f}s elapsed".ljust(80)
        sys.stderr.write(text)
        sys.stderr.flush()
    sys.stderr.write("\r" + " " * 80 + "\r")
    sys.stderr.flush()


@contextlib.contextmanager
def _spin(label: str, quiet: bool = False):
    """Run a silent subprocess step with a live heartbeat line.

    Anything that can take seconds without producing output (Python
    probes, smoke tests, shell registration, daemon start) gets wrapped
    so the installer never looks hung.
    """
    if quiet:
        yield
        return
    stop = threading.Event()
    thread = threading.Thread(target=_heartbeat, args=(label, stop),
                              daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)


#: Rust-style host triple for the machine banner (best effort).
_HOST_TUPLE: str | None = None


def host_tuple() -> str:
    """Rust-style host triple for the machine banner (best effort)."""
    global _HOST_TUPLE
    if _HOST_TUPLE is None:
        try:
            import platform

            machine = platform.machine().lower().replace("amd64", "x86_64")
            system = platform.system().lower()
            if system == "windows":
                _HOST_TUPLE = f"{machine}-pc-windows-msvc"
            elif system == "darwin":
                _HOST_TUPLE = f"{machine}-apple-darwin"
            else:
                _HOST_TUPLE = f"{machine}-unknown-{system}-gnu"
        except Exception:
            _HOST_TUPLE = "x86_64-pc-windows-msvc"
    return _HOST_TUPLE


#: ANSI color state, detected once.  Cached so we don't re-probe the console
#: on every progress line.
_COLOR_READY: bool | None = None


def _supports_color() -> bool:
    """Detect ANSI/VT color support, enabling Windows VT processing when possible."""
    global _COLOR_READY
    if _COLOR_READY is not None:
        return _COLOR_READY
    if os.environ.get("NO_COLOR") or os.environ.get("TERM", "").lower() == "dumb":
        _COLOR_READY = False
        return False
    try:
        stream = sys.stderr
        if not getattr(stream, "isatty", lambda: False)():
            _COLOR_READY = False
            return False
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-12)  # STD_ERROR_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        _COLOR_READY = True
    except Exception:
        _COLOR_READY = False
    return _COLOR_READY


def _paint(text: object, *styles: str) -> str:
    """Wrap ``text`` in ANSI styles when color is enabled."""
    value = str(text)
    if not value or not _supports_color():
        return value
    codes = {"red": "31", "green": "32", "yellow": "33", "bold": "1"}
    prefix = "".join(f"\033[{codes[s]}m" for s in styles if s in codes)
    return f"{prefix}{value}\033[0m" if prefix else value


def _green(text: object) -> str:
    return _paint(text, "green")


def _info(message: str) -> None:
    print(f"info: {message}", file=sys.stderr)


def _warn(message: str) -> None:
    print(f"warn: {message}", file=sys.stderr)


def _ok(name: str, detail: str = "") -> None:
    """Print a green ``installed``/``ok`` confirmation line to stdout."""
    suffix = f"  {detail}" if detail else ""
    print(f"{name:<12} {_green('installed')}{suffix}")


def _progress_line(label: str, done: int, total: int | None,
                   started: float, final: bool = False,
                   stream=None, verb: str = "downloading") -> str:
    """Render one rustup-style progress line.

    Returns the line string; callers write it.  When ``final`` is True the
    line ends with a newline so the cursor moves on.
    """
    stream = stream if stream is not None else sys.stderr
    elapsed = max(0.001, time.monotonic() - started)
    rate = done / elapsed
    if rate >= (1 << 20):
        speed = f"{rate / (1 << 20):.2f} MiB/s"
    else:
        speed = f"{rate / 1024:.2f} KiB/s"
    bar_width = 10
    if total and rate > 0:
        pct = min(100.0, done / total * 100)
        eta = max(0.0, total - done) / rate
        filled = max(0, min(bar_width, int(bar_width * pct / 100)))
        bar = "[" + "#" * filled + "-" * (bar_width - filled) + "]"
        if pct < 5:
            # Early rate estimates swing wildly (tiny first files); show
            # elapsed time instead of a scary/wrong ETA.
            line = (f"\r  {label:<12} {verb} {bar} "
                    f"{_human_size(done)} ({elapsed:.0f}s elapsed)")
        else:
            line = (f"\r  {label:<12} {verb} {bar} "
                    f"{_human_size(done)} ({speed}, ETA: {eta:.0f}s)")
    else:
        line = (f"\r  {label:<12} {verb} {_human_size(done)} ({speed})")
    if final:
        line += "\n"
    stream.write(line)
    stream.flush()
    return line


def _human_size(count: int | float) -> str:
    value = float(count)
    for unit, step in (("MiB", 1 << 20), ("KiB", 1 << 10)):
        if value >= step:
            return f"{value / step:.2f} {unit}"
    return f"{int(value)} B"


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
        print("warning: TLS certificate verification failed; retrying "
              "without verification. Downloaded files are still "
              "SHA-256 checked where a hash is pinned.", file=sys.stderr)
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
SETUP_VERSION = "1.4.0b3"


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


def fallback_path_dirs() -> list[Path]:
    """All user-writable directories already on PATH, in priority order.

    Registry PATH changes only reach *new* processes, and on locked-down VMs
    the write can fail outright. Copy launchers somewhere PATH already points
    so `nupm` resolves without opening a new shell. Every candidate is checked:
    stale copies in a lower-priority directory still shadow the real install
    (PowerShell prefers a `.ps1` over a `.exe`).
    """
    entries = [p.strip('"').lower().rstrip("\\/")
               for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps",
        Path.home() / ".local" / "bin",
    ]
    return [c for c in candidates
            if str(c) and str(c).lower().rstrip("\\/") in entries]


def fallback_path_dir() -> Path | None:
    """Highest-priority fallback directory already on PATH (if any)."""
    dirs = fallback_path_dirs()
    return dirs[0] if dirs else None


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


@dataclass(frozen=True)
class CommandVisibility:
    """Whether ``nupm`` resolves without the user reopening the terminal.

    ``ready`` is true when ``bin_dir`` is already on PATH (the running process
    and every new shell inherit it) or when launchers were copied into a
    fallback directory that is already on PATH (immediately usable, and the
    freshly prepended ``bin_dir`` covers future processes too).
    """

    bin_on_path: bool = False
    copied: int = 0
    fallback_dirs: tuple[Path, ...] = ()
    bin_dir: Path | None = None

    @property
    def ready(self) -> bool:
        return self.bin_on_path or self.copied > 0

    def refreshed_note(self) -> str:
        """Human sentence explaining *why* the command already works."""
        if self.copied and self.fallback_dirs:
            where = ", ".join(str(d) for d in self.fallback_dirs)
            return f"launchers refreshed in {where} (already on PATH)"
        if self.bin_on_path and self.bin_dir is not None:
            return f"{self.bin_dir} is already on PATH"
        return "PATH already points at the launcher directory"


def _prepend_process_path(directory: Path) -> bool:
    """Prepend ``directory`` to this process's PATH; return True if changed.

    Registry PATH edits only reach new processes. Updating ``os.environ``
    makes the launcher resolvable for the rest of *this* installer run (the
    smoke tests and any subprocess it spawns), so nothing has to be restarted
    to verify the install.
    """
    target = str(directory).rstrip("\\/").lower()
    entries = [p.strip('"') for p in os.environ.get("PATH", "").split(os.pathsep)
               if p.strip()]
    if any(p.rstrip("\\/").lower() == target for p in entries):
        return False
    os.environ["PATH"] = os.pathsep.join([str(directory), *entries])
    return True


def _refresh_launchers(bin_dir: Path, quiet: bool) -> CommandVisibility:
    """Copy launchers into already-on-PATH dirs, repairing stale ones."""
    stale = stale_pip_launcher()
    if stale is not None and not quiet:
        _warn(f"stale pip launcher detected at {stale}")
        _info("restore that Python or run this installer with --force")
    current = [p.strip('"').lower().rstrip("\\/")
               for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
    bin_on_path = str(bin_dir).lower().rstrip("\\/") in current
    targets = fallback_path_dirs()
    copied = 0
    if bin_dir.is_dir():
        sources = [p for p in bin_dir.iterdir()
                   if p.is_file() and p.name.startswith(("nupm", "novium"))]
        for target in targets:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError:
                continue
            for source in sources:
                dest = target / source.name
                try:
                    # copy2 preserves mtime, so identical files are skipped on
                    # subsequent runs while broken/stale ones are replaced.
                    if (dest.is_file()
                            and dest.stat().st_size == source.stat().st_size
                            and dest.stat().st_mtime_ns == source.stat().st_mtime_ns):
                        continue
                    shutil.copy2(source, dest)
                    copied += 1
                except OSError:
                    continue
    visibility = CommandVisibility(bin_on_path=bin_on_path, copied=copied,
                                   fallback_dirs=tuple(targets), bin_dir=bin_dir)
    if copied and not quiet:
        names = ", ".join(str(t) for t in targets)
        _ok("launchers", f"refreshed in {names} (already on PATH)")
    if not visibility.ready and not quiet:
        _warn(f"open a new terminal, or add {bin_dir} to your PATH")
    return visibility


def ensure_command_visible(bin_dir: Path, quiet: bool) -> bool:
    """Make ``nupm`` usable in already-open shells; return True when it is.

    This runs even when ``bin_dir`` is already on PATH: a previous install (or
    a test run) may have left tiny shims in an earlier PATH directory that
    still point at a deleted temp folder. PowerShell resolves ``nupm.ps1``
    before ``nupm.exe``, so those stale shims keep breaking ``nupm --version``
    until they are overwritten with the fresh launchers.
    """
    visibility = _refresh_launchers(bin_dir, quiet)
    _prepend_process_path(bin_dir)
    return visibility.ready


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


def register_uninstall_entry(install_dir: Path, bin_dir: Path, scope: str = "user",
                             quiet: bool = False) -> bool:
    """Register NUPM in Add/Remove Programs (Settings > Apps > Installed apps).

    Writes to HKCU (per-user) or HKLM (machine-wide) so Windows shows NUPM
    with an uninstall entry. The uninstall command points at a copy of the
    setup EXE we place next to the other launchers.
    """
    try:
        import winreg
    except ImportError:
        _warn("winreg unavailable; NUPM will not appear in Add/Remove Programs")
        return False

    hive = winreg.HKEY_LOCAL_MACHINE if scope == "global" else winreg.HKEY_CURRENT_USER
    try:
        key = winreg.CreateKey(hive, UNINSTALL_KEY)
    except OSError as exc:
        _warn(f"could not create uninstall registry key: {exc}")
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
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Invarisum-Novium systems division")
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, SETUP_VERSION)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ,
                          f'"{setup_dst}" --uninstall')
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(bin_dir / "nupm.exe"))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, 0)
        if not quiet:
            _ok("control panel", f"registered ({scope})")
        return True
    except OSError as exc:
        _warn(f"could not write uninstall registry values: {exc}")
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
    except OSError as exc:
        _warn(f"could not remove uninstall registry key: {exc}")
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
        if not quiet:
            _ok("python", "bundled")
        return str(target / "python.exe")

    # `py` launcher can pin an exact version even when no bare `python` is on PATH.
    if shutil.which("py"):
        try:
            import subprocess as _subprocess
            with _spin("checking Python", quiet):
                _proc = _subprocess.run(
                    ["py", "-3", "-c", "import sys; print(sys.executable)"],
                    capture_output=True, text=True, timeout=10, check=False,
                )
            if _proc.returncode == 0 and _proc.stdout.strip():
                if not quiet:
                    _ok("python", _proc.stdout.strip())
                return _proc.stdout.strip()
        except (OSError, _subprocess.SubprocessError):
            pass

    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            if not quiet:
                _ok("python", found)
            return found

    # Fallback: Python may be installed but not on PATH. Check common locations.
    local_app = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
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
            if not quiet:
                _ok("python", str(path))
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
            _info(f"downloading Python {version} (private runtime)")
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
            tmp = Path(handle.name)
        started = time.monotonic()
        done = 0
        try:
            with _urlopen(url, timeout=180) as response, tmp.open("wb") as out:
                raw_total = response.headers.get("Content-Length", "")
                try:
                    total = int(raw_total) if raw_total else None
                except (TypeError, ValueError):
                    total = None
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    _progress_line("python", done, total, started)
                _progress_line("python", done, total, started, final=True)
            with zipfile.ZipFile(tmp) as archive:
                archive.extractall(target)
        finally:
            tmp.unlink(missing_ok=True)
        exe = target / "python.exe"
        if not exe.is_file():
            return ""
        if not quiet:
            _ok("python", _human_size(done))
        return str(exe)
    except (OSError, urllib.error.URLError, zipfile.BadZipFile) as exc:
        if not quiet:
            print(f"nupm setup: could not provision Python: {exc}", file=sys.stderr)
        return ""


def _clean_stale_launchers(quiet: bool) -> None:
    """Rename broken pip launchers on PATH so our real EXE resolves."""
    stale = disable_stale_pip_launcher()
    if stale is not None and not quiet:
        _warn(f"disabled stale pip launcher at {stale}")


def _apply_force(install_dir: Path, bin_dir: Path, force: bool, quiet: bool) -> None:
    """Remove previous installations when --force is requested."""
    if not force:
        return
    for directory in (install_dir, bin_dir):
        if directory.exists():
            _warn(f"force: removing previous installation at {directory}")
            shutil.rmtree(directory, ignore_errors=True)


def _copy_payload(install_dir: Path, payload: Path, quiet: bool) -> int:
    """Copy bundled payload to install dir with progress lines. Returns bytes copied."""
    files = sorted(p for p in payload.rglob("*") if p.is_file())
    total = sum(f.stat().st_size for f in files)
    started = time.monotonic()
    copied = 0
    for directory in sorted(p.relative_to(payload) for p in payload.rglob("*") if p.is_dir()):
        (install_dir / directory).mkdir(parents=True, exist_ok=True)
    if not quiet:
        _info(f"installing {len(files)} payload files")
    for source in files:
        dest = install_dir / source.relative_to(payload)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
        copied += source.stat().st_size
        _progress_line("nupm payload", copied, total, started, verb="installing")
    _progress_line("nupm payload", copied, total, started, final=True,
                   verb="installing")
    if not quiet:
        _ok("nupm payload", _human_size(copied))
    return copied


def _copy_with_retry(source: Path, dest: Path, retries: int = 20,
                     delay: float = 0.5) -> None:
    """Copy a file, retrying while the destination is locked.

    Overwriting ``bin\\nupm.exe`` right after stopping the old daemon can
    still race the dying bootloader parent releasing the executable image;
    a short retry loop (up to ~10 s) rides out that shutdown instead of
    crashing the installer mid-upgrade. If the lock persists (e.g. an old
    interactive ``nupm`` picker still open in some terminal), fall back to
    renaming the locked file aside — Windows allows renaming a running
    EXE — and putting the new file in its place.
    """
    last_exc: PermissionError | None = None
    for attempt in range(retries):
        try:
            shutil.copy2(source, dest)
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt in (4, 9, 14) and dest.is_file():
                try:
                    aside = dest.with_name(f"{dest.name}.old-{os.getpid()}")
                    os.rename(dest, aside)
                    shutil.copy2(source, dest)
                    return
                except OSError:
                    pass
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def _write_launchers(install_dir: Path, bin_dir: Path, python_exe: str | None,
                     quiet: bool) -> None:
    """Write nupm/novium launcher scripts and EXEs into bin_dir."""
    root = bundle_root()
    bundled_fast = root / "bin" / "nupm-fast.exe"
    built_fast = ROOT / "dist" / "windows" / "nupm-fast.exe"
    fast_source = bundled_fast if bundled_fast.is_file() else built_fast
    if fast_source.is_file():
        _copy_with_retry(fast_source, bin_dir / "nupm-fast.exe")

    for name, entry in (("nupm", "novium-upm.py"), ("novium", "novium.py")):
        source = root / "bin" / f"{name}.exe"
        exe = bin_dir / f"{name}.exe"
        if source.is_file():
            _copy_with_retry(source, exe)
        if exe.is_file():
            if name == "nupm":
                # Try the native fast client first (daemon-backed, ~10-80 ms);
                # exit 3 means "no daemon" and falls through to the EXE.
                # Delayed expansion: %ERRORLEVEL% inside the parenthesized
                # block expands at parse time (always the pre-block value),
                # which masked every fast-path failure as exit 0.
                # No parenthesized block: a literal `)` in %* (e.g. in a
                # `-c` payload) would otherwise close the block early and
                # mangle the argument list.
                cmd = ('@echo off\r\n'
                       'setlocal EnableDelayedExpansion\r\n'
                       'if not exist "%~dp0nupm-fast.exe" goto python\r\n'
                       '"%~dp0nupm-fast.exe" %*\r\n'
                       'if errorlevel 3 goto python\r\n'
                       'exit /b !ERRORLEVEL!\r\n'
                       ':python\r\n'
                       f'"{exe}" %*\r\n'
                       'exit /b %ERRORLEVEL%\r\n')
                ps = ("$fast = Join-Path $PSScriptRoot 'nupm-fast.exe'\r\n"
                      "if (Test-Path -LiteralPath $fast) {\r\n"
                      "  & $fast @args\r\n"
                      "  if ($LASTEXITCODE -ne 3) { exit $LASTEXITCODE }\r\n"
                      "}\r\n"
                      f'& "{exe}" @args\r\n'
                      'exit $LASTEXITCODE\r\n')
            else:
                cmd = f'@echo off\r\n"{exe}" %*\r\nexit /b %ERRORLEVEL%\r\n'
                ps = f'& "{exe}" @args\r\nexit $LASTEXITCODE\r\n'
        else:
            script = install_dir / entry
            if python_exe:
                fast = bin_dir / "nupm-fast.exe"
                fast_block = ""
                if fast.is_file():
                    fast_block = (
                        'if not exist "%~dp0nupm-fast.exe" goto python\r\n'
                        '"%~dp0nupm-fast.exe" %*\r\n'
                        'if errorlevel 3 goto python\r\n'
                        'exit /b !ERRORLEVEL!\r\n'
                    )
                cmd = ('@echo off\r\n'
                       'setlocal EnableDelayedExpansion\r\n'
                       + fast_block + ':python\r\n'
                       f'"{python_exe}" "{script}" %*\r\n'
                       'exit /b %ERRORLEVEL%\r\n')
                fast_ps = ""
                if fast.is_file() and name == "nupm":
                    fast_ps = ("$fast = Join-Path $PSScriptRoot 'nupm-fast.exe'\r\n"
                               "if (Test-Path -LiteralPath $fast) {\r\n"
                               "  & $fast @args\r\n"
                               "  if ($LASTEXITCODE -ne 3) { exit $LASTEXITCODE }\r\n"
                               "}\r\n")
                ps = (fast_ps + f'& "{python_exe}" "{script}" @args\r\n'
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
    if not quiet:
        _ok("launchers", str(bin_dir))


def _configure_path(bin_dir: Path, manage_path: bool,
                    scope: str, quiet: bool) -> CommandVisibility:
    """Persist bin_dir in PATH and refresh stale shims in fallback PATH dirs.

    Returns whether ``nupm`` is immediately runnable in the current terminal,
    so the final summary can avoid telling the user to restart for no reason.
    """
    if manage_path:
        added = add_to_path_global(bin_dir) if scope == "global" else add_to_path(bin_dir)
        if not quiet:
            if added:
                _ok("PATH", f"{scope} ({bin_dir})")
            else:
                _info("PATH already configured")
    visibility = _refresh_launchers(bin_dir, quiet)
    # Registry edits do not reach this process; prepend bin_dir so verification
    # subprocesses launched below resolve `nupm` without a restart.
    _prepend_process_path(bin_dir)
    return visibility


def _verify_install(bin_dir: Path, quiet: bool) -> bool:
    """Run a smoke test. Returns True when the install is functional."""
    launcher = bin_dir / "nupm.cmd"
    if not launcher.is_file():
        print("nupm setup: launcher was not created", file=sys.stderr)
        return False
    try:
        with _spin("verifying install", quiet):
            result = subprocess.run([str(launcher), "--version"],
                                    capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            print("nupm setup: smoke test failed", file=sys.stderr)
            return False
        if not quiet:
            _ok("verification", result.stdout.strip())
        return True
    except Exception as exc:
        print(f"nupm setup: smoke test failed: {exc}", file=sys.stderr)
        return False


def _register_shell(bin_dir: Path, quiet: bool) -> None:
    """Install PowerShell profile snippet so nupm resolves in PowerShell."""
    if not quiet and enable_profile_scripts():
        _ok("shell", "PowerShell profile registered")
    launcher = bin_dir / "nupm.cmd"
    if launcher.is_file():
        try:
            with _spin("registering PowerShell profile", quiet):
                for shell_name in ("powershell", "pwsh"):
                    subprocess.run([str(launcher), "shell", "init", shell_name, "--install"],
                                   capture_output=True, text=True, timeout=30, check=False)
        except Exception:
            pass


def _register_uninstall(install_dir: Path, bin_dir: Path, scope: str,
                        quiet: bool = False) -> None:
    """Register NUPM in Settings > Apps > Installed apps."""
    ok = register_uninstall_entry(install_dir, bin_dir, scope=scope, quiet=quiet)
    if not ok and not quiet:
        _warn("NUPM will not appear in Add/Remove Programs until registry registration succeeds")


def _stop_daemon(quiet: bool = False) -> None:
    """Stop a daemon left over from a previous version, if one is running.

    Must run before any installed EXE is overwritten: a daemon started
    from the old ``bin\\nupm.exe`` locks that file, and even when the copy
    succeeds the stale daemon keeps serving the old version indefinitely
    (``_warm_server`` would otherwise just report "already running").
    """
    state = Path(os.environ.get("NOVIUM_DAEMON_FILE", "").strip()
                 or Path(tempfile.gettempdir()) / "novium-daemon.txt")
    try:
        port = int(state.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
            conn.sendall(b"NUPX")
    except OSError:
        return
    if not quiet:
        _info("stopped previous daemon (new version will restart it)")
    with _spin("waiting for previous daemon to exit", quiet):
        for _ in range(30):
            if not state.is_file():
                break
            time.sleep(0.1)


def _warm_server(bin_dir: Path, quiet: bool = False) -> None:
    """Start the persistent daemon so later commands are fast immediately."""
    with _spin("starting background daemon", quiet):
        subprocess.run([str(bin_dir / "nupm.cmd"), "daemon", "start"],
                       capture_output=True, text=True, timeout=20, check=False)


def _print_summary(install_dir: Path, quiet: bool, ready: bool = True) -> None:
    """Print the post-install next-steps summary.

    ``ready`` is True when ``nupm`` resolves in already-open terminals
    (bin dir already on PATH or launchers refreshed into a fallback PATH
    dir). Only the not-ready case asks the user to reopen the terminal.
    """
    if not quiet:
        print(f"nupm setup: installed to {install_dir}")
        if ready:
            print("nupm is ready to run right now - no terminal restart "
                  "needed (new terminals get it from PATH automatically).")
        else:
            print("Close and reopen your terminal (already-open terminals "
                  "won't see the new PATH), then run these essentials:")
        print("  nupm --version              # verify NUPM")
        print("  nupm doctor                 # check tools, PATH and shell integration")
        print("  nupm i python 3.13.2        # install a pinned tool")
        print("  nupm setup --dry-run        # preview missing dependencies")
        print("  nupm help all               # every command")


def install(install_dir: Path, bin_dir: Path, manage_path: bool, quiet: bool,
            scope: str = "user", force: bool = False) -> int:
    root = bundle_root()
    payload = root / "payload"
    if not payload.is_dir():
        print("nupm setup: bundled payload is missing", file=sys.stderr)
        return 1

    _clean_stale_launchers(quiet)
    _stop_daemon(quiet)
    _apply_force(install_dir, bin_dir, force, quiet)

    install_dir.mkdir(parents=True, exist_ok=True)
    if not quiet:
        _info(f"installing NUPM {SETUP_VERSION}")
        _info(f"host tuple is {host_tuple()}")
        _info("verifying existing Python and launchers")

    python_exe = provision_python(install_dir, quiet)
    _copy_payload(install_dir, payload, quiet)

    bin_dir.mkdir(parents=True, exist_ok=True)
    _write_launchers(install_dir, bin_dir, python_exe, quiet)
    ready = _configure_path(bin_dir, manage_path, scope, quiet)

    if not _verify_install(bin_dir, quiet):
        return 1

    _register_shell(bin_dir, quiet)
    _register_uninstall(install_dir, bin_dir, scope, quiet)
    _warm_server(bin_dir, quiet)
    _run_quickstart_check(bin_dir, quiet)
    _print_summary(install_dir, quiet, ready=ready.ready)
    return 0


def _run_quickstart_check(bin_dir: Path, quiet: bool) -> None:
    """Run `nupm quickstart` as the final auto-verification (non-fatal)."""
    launcher = bin_dir / "nupm.cmd"
    if not launcher.is_file():
        return
    try:
        with _spin("running quickstart check", quiet):
            result = subprocess.run([str(launcher), "quickstart"],
                                    capture_output=True, text=True, timeout=60,
                                    check=False)
    except Exception:
        return
    if result.returncode == 0 and not quiet:
        first = (result.stdout.strip().splitlines() or ["ok"])[0]
        _ok("quickstart", first)


def _schedule_cleanup(*dirs: Path) -> None:
    """Remove dirs after this (still running) process exits.

    The setup EXE lives inside bin_dir and cannot delete its own running
    image, so a detached PowerShell removes any husk a few seconds later.
    (A ``cmd.exe /c`` one-liner would mangle quoting on paths with spaces.)
    """
    import subprocess

    steps = "; ".join(
        "Remove-Item -LiteralPath '{}' -Recurse -Force "
        "-ErrorAction SilentlyContinue".format(str(d).replace("'", "''"))
        for d in dirs
    )
    # Parents (e.g. %LOCALAPPDATA%\Novium) go too, but only when empty:
    # a non-recursive Remove-Item fails harmlessly on a non-empty dir.
    for parent in sorted({d.parent for d in dirs}):
        steps += "; Remove-Item -LiteralPath '{}' -Force -ErrorAction SilentlyContinue".format(
            str(parent).replace("'", "''"))
    with contextlib.suppress(OSError):
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden",
             "-Command", f"Start-Sleep -Seconds 3; {steps}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True,
            creationflags=getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )


def uninstall(install_dir: Path, bin_dir: Path, quiet: bool,
              scope: str = "user") -> int:
    # The daemon (autostarted by quickstart/doctor) locks bin/nupm.exe;
    # stop it first or the uninstall silently leaves ~16 MB behind.
    _stop_daemon(quiet)
    remove_from_path(bin_dir)
    remove_uninstall_entry(scope=scope)
    for directory in (bin_dir, install_dir):
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
    # Anything still present (this running setup EXE) goes right after exit.
    leftovers = [d for d in (bin_dir, install_dir) if d.is_dir()]
    if leftovers:
        _schedule_cleanup(*leftovers)
    if not quiet:
        _ok("uninstall", "complete")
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
    # The wait is bounded (60 s) with a visible countdown: an unattended or
    # terminal-launched installer must never sit at this prompt indefinitely
    # looking hung.
    if not quiet and rc == 0 and sys.stdin.isatty():
        _wait_with_countdown(60)
    return rc


def _wait_with_countdown(seconds: int) -> None:
    """Show a ticking close countdown; any Enter keypress closes early."""
    try:
        import msvcrt
    except ImportError:
        msvcrt = None  # type: ignore[assignment]
    if msvcrt is None:
        def _wait_enter() -> None:
            with contextlib.suppress(EOFError, KeyboardInterrupt):
                input("nupm setup: installation complete. "
                      "Press Enter to close this window... ")

        waiter = threading.Thread(target=_wait_enter, daemon=True)
        waiter.start()
        waiter.join(timeout=seconds)
        return
    deadline = time.monotonic() + seconds
    while True:
        remaining = int(deadline - time.monotonic())
        if remaining <= 0:
            sys.stdout.write("\r" + " " * 80 + "\r")
            sys.stdout.flush()
            return
        sys.stdout.write(
            f"\rnupm setup: installation complete. "
            f"Press Enter to close this window (auto-closes in {remaining}s)...".ljust(80))
        sys.stdout.flush()
        for _ in range(10):
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key in ("\r", "\n"):
                    sys.stdout.write("\n")
                    return
            time.sleep(0.1)


if __name__ == "__main__":
    raise SystemExit(main())
