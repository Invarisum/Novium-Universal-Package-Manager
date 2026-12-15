"""Fresh-PC onboarding: scan, install (with approval) and register NUPM.

``nupm setup`` is the explicit command that makes a bare machine usable:

1. :func:`scan` probes the host for the tools NUPM relies on (a real Python
   3.10+, git, curl, pip, plus optional build/language tools).
2. :func:`build_plan` turns gaps into a short, readable list of actions. Every
   action carries the exact command that would fix it; nothing is executed
   without approval.
3. :func:`apply_plan` runs the approved steps (never with ``shell=True``),
   attempting elevation for ``--global`` only when it is actually available.
4. :func:`register` installs the ``nupm``/``novium`` launchers, persists them on
   PATH, installs the shell snippets (including PowerShell) and verifies them.

Everything here is stdlib-only so it works from the frozen ``nupm.exe`` on a PC
that has nothing else installed.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: When running under pytest, skip winget/registry/common-path fallback
#: detection so monkeypatched _which() results are authoritative.
_RUNNING_UNDER_PYTEST = "pytest" in sys.modules

_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_PROBE_CACHE: dict[tuple[str, ...], str] = {}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InstallStep:
    """One executable fix. An empty command means a manual instruction."""

    command: tuple[str, ...]
    note: str = ""
    requires_admin: bool = False
    engine_key: str = ""       # install via nupm.engine instead of a shell command
    version: str = ""          # requested version for an engine install

    @property
    def display(self) -> str:
        if self.engine_key:
            return f"nupm engine install {self.engine_key}{('@' + self.version) if self.version else ''}"
        return shlex.join(self.command) if self.command else self.note


@dataclass(frozen=True)
class Requirement:
    key: str
    label: str
    exe: str
    kind: str = "tool"
    why: str = ""
    required: bool = False
    min_version: tuple[int, ...] = (3, 10)
    version_args: tuple[str, ...] = ("--version",)
    candidates: tuple[tuple[str, tuple[str, ...]], ...] = ()
    engine_key: str = ""
    installers: dict[str, dict[str, tuple[InstallStep, ...]]] = field(default_factory=dict)
    #: Winget package ID for detection when the exe is not on PATH.
    winget_id: str = ""
    #: Display-name hints to match in Windows uninstall registry keys.
    registry_hints: tuple[str, ...] = ()
    #: Common executable names to search in Program Files when not on PATH.
    common_exes: tuple[str, ...] = ()

    def steps_for(self, platform: str, scope: str) -> tuple[InstallStep, ...]:
        # On Windows use winget/choco (full Python); on other platforms use the
        # engine (embeddable zip). Bare ``python`` on Windows is often a
        # WindowsApps stub, so don't route through the engine there.
        if self.engine_key and not (self.key == "python" and platform == "windows"):
            return (InstallStep((), note="install with NUPM's engine",
                                engine_key=self.engine_key),)
        by_scope = self.installers.get(platform, {})
        return by_scope.get(scope) or by_scope.get("user", ())


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    kind: str  # "install" | "upgrade" | "register" | "manual"
    current: str
    wanted: str
    reason: str
    steps: tuple[InstallStep, ...] = ()
    required: bool = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def is_frozen() -> bool:
    """True when running from a PyInstaller-style self-contained executable."""
    return bool(getattr(sys, "frozen", False))


def platform_key() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def parse_version(text: str) -> tuple[int, ...]:
    match = _VERSION_RE.search(str(text or ""))
    if not match:
        return ()
    return tuple(int(part or 0) for part in match.groups())


def version_text(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def _run(argv: Iterable[str], *, timeout: float = 8.0) -> str:
    key = tuple(argv)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    try:
        proc = subprocess.run(
            list(argv), capture_output=True, text=True, timeout=timeout, check=False,
        )
        if proc.returncode != 0:
            text = ""
        else:
            text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError):
        text = ""
    _PROBE_CACHE[key] = text
    return text


def _which(candidate: tuple[str, tuple[str, ...]]) -> tuple[str, tuple[str, ...]] | None:
    exe, prefix = candidate
    if not shutil.which(exe):
        return None
    return exe, prefix


def _winget_installed(product_id: str) -> bool:
    """Return True if winget reports a package as installed."""
    try:
        proc = subprocess.run(
            ("winget", "list", "--id", product_id, "--disable-interactivity",
             "--source", "winget"),
            capture_output=True, text=True, timeout=10, check=False,
        )
        return proc.returncode == 0 and product_id.lower() in proc.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def _winreg_installed(name_hints: tuple[str, ...]) -> bool:
    """Check Windows uninstall registry keys for a matching display name."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg
    except ImportError:
        return False
    roots = (
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for root, sub in roots:
        try:
            with winreg.OpenKey(root, sub) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        subkey_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, subkey_name) as sk:
                            try:
                                disp = winreg.QueryValueEx(sk, "DisplayName")[0]
                            except OSError:
                                continue
                            for hint in name_hints:
                                if hint.lower() in str(disp).lower():
                                    return True
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def _common_path_installed(candidates: tuple[str, ...]) -> bool:
    """Check common Windows install directories for an executable.

    Only checks immediate children of known install roots (not a recursive
    rglob, which would be very slow on Program Files).
    """
    if not sys.platform.startswith("win"):
        return False
    roots = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")),
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        # Check the root itself and one level deep (most installers put
        # the exe at Program Files\<App>\<exe>.exe or Program Files\<exe>).
        for entry in root.iterdir():
            if entry.is_file() and entry.name in candidates:
                return True
            if entry.is_dir():
                for sub in entry.iterdir():
                    if sub.is_file() and sub.name in candidates:
                        return True
    return False


def find_python(
    *,
    candidates: Iterable[tuple[str, tuple[str, ...]]] | None = None,
    version_args: tuple[str, ...] = (
        "-c", "import sys;print('.'.join(map(str,sys.version_info[:3])))",
    ),
    min_version: tuple[int, ...] = (3, 10),
    require_ok: bool = False,
) -> tuple[str, tuple[str, ...], tuple[int, ...]] | None:
    """Find a *working* Python, not just a name on PATH.

    ``python`` can be a WindowsApps stub, an old interpreter, or a broken
    alias. ``py`` can also exist but have no registered interpreters. Probe
    each candidate in order and only accept one that reports Python >=
    ``min_version``. If nothing usable is found, return the first candidate
    that at least exists so callers can report "needs upgrade" instead of
    "missing"; with ``require_ok`` return only a usable interpreter.
    """
    search = tuple(candidates) if candidates is not None else (
        ("python", ()), ("python3", ()), ("py", ("-3",)),
    )
    need = tuple(min_version)
    first_installed: tuple[str, tuple[str, ...], tuple[int, ...]] | None = None
    for candidate in search:
        found = _which(candidate)
        if not found:
            continue
        exe, prefix = found
        text = _run((exe, *prefix, *version_args))
        version = parse_version(text)
        if first_installed is None:
            first_installed = (exe, prefix, version)
        if not need or (version and version >= need):
            return exe, prefix, version
    if require_ok:
        return None
    return first_installed


def python_interpreter() -> tuple[str, tuple[str, ...]]:
    """Best standalone Python interpreter for generated launchers."""
    found = find_python(require_ok=True)
    if found:
        return found[0], found[1]
    # NUPM itself is already running on Python; prefer that over a bare
    # ``python`` name which may not be on PATH (notably on Windows with `py`).
    exe = sys.executable
    if exe and not is_frozen():
        return exe, ()
    return ("python", ())


def _winget(product: str, scope: str) -> InstallStep:
    return InstallStep((
        "winget", "install", "--id", product, "--silent",
        "--accept-package-agreements", "--accept-source-agreements",
        "--scope", "user" if scope == "user" else "machine",
    ), requires_admin=scope != "user")


def _choco(product: str) -> InstallStep:
    return InstallStep(("choco", "install", product, "-y"),
                       note=f"choco install {product} -y", requires_admin=True)


def _apt(package: str) -> InstallStep:
    return InstallStep(("apt-get", "install", "-y", package),
                       note=f"apt-get install -y {package}", requires_admin=True)


def _brew(package: str) -> InstallStep:
    return InstallStep(("brew", "install", package),
                       note=f"brew install {package}")


def _manual(note: str) -> InstallStep:
    return InstallStep((), note=note)


# ---------------------------------------------------------------------------
# Requirement catalogue
# ---------------------------------------------------------------------------

def requirements() -> dict[str, Requirement]:
    py = Requirement(
        key="python", label="Python 3.10+", exe="python", kind="runtime",
        why="NUPM itself runs on Python 3.10 or newer", required=True,
        min_version=(3, 10),
        version_args=("-c", "import sys;print('.'.join(map(str,sys.version_info[:3])))"),
        candidates=(("python", ()), ("python3", ()), ("py", ("-3",))),
        engine_key="python",
        winget_id="Python.Python.3.13",
        registry_hints=("Python 3.13", "Python 3.12", "Python 3.11", "Python 3.10"),
        common_exes=("python.exe", "python3.exe"),
        installers={
            "windows": {
                "user": (_winget("Python.Python.3.13", "user"),),
                "global": (_winget("Python.Python.3.13", "global"),
                           _choco("python")),
            },
            "linux": {
                "user": (_manual("Install Python 3.10+ with your distro package "
                                 "manager or pyenv, then re-run `nupm setup`."),),
                "global": (_apt("python3"),),
            },
            "darwin": {
                "user": (_brew("python@3.13"),),
                "global": (_brew("python@3.13"),),
            },
        },
    )

    git = Requirement(
        key="git", label="git", exe="git", kind="vcs",
        why="needed for the source-install fallback and project workflows",
        candidates=(("git", ()),),
        winget_id="Git.Git",
        registry_hints=("Git", "Git version"),
        common_exes=("git.exe",),
        installers={
            "windows": {"user": (_winget("Git.Git", "user"),),
                        "global": (_winget("Git.Git", "global"), _choco("git"))},
            "linux": {"user": (_manual("Install git with your distro package manager."),),
                      "global": (_apt("git"),)},
            "darwin": {"user": (_brew("git"),), "global": (_brew("git"),)},
        },
    )
    curl = Requirement(
        key="curl", label="curl", exe="curl", kind="network",
        why="used by the POSIX installer and by nupm fetch",
        candidates=(("curl", ()),),
        winget_id="cURL.cURL",
        registry_hints=("curl", "cURL"),
        common_exes=("curl.exe",),
        installers={
            "windows": {"user": (_winget("cURL.cURL", "user"),),
                        "global": (_winget("cURL.cURL", "global"),)},
            "linux": {"user": (_manual("Install curl with your distro package manager."),),
                      "global": (_apt("curl"),)},
            "darwin": {"user": (), "global": ()},  # curl ships with macOS
        },
    )
    pip = Requirement(
        key="pip", label="pip", exe="pip", kind="python",
        why="lets NUPM install Python packages into isolated environments",
        candidates=(("pip", ()), ("pip3", ())),
        installers={
            "windows": {"user": (InstallStep(("python", "-m", "ensurepip", "--upgrade")),),
                        "global": (InstallStep(("python", "-m", "ensurepip", "--upgrade")),)},
            "linux": {"user": (InstallStep(("python3", "-m", "ensurepip", "--upgrade", "--user")),),
                      "global": (InstallStep(("python3", "-m", "ensurepip", "--upgrade")),)},
            "darwin": {"user": (InstallStep(("python3", "-m", "ensurepip", "--upgrade", "--user")),),
                       "global": (InstallStep(("python3", "-m", "ensurepip", "--upgrade")),)},
        },
    )
    cmake = Requirement(
        key="cmake", label="cmake", exe="cmake", kind="build",
        why="builds the native Novium C ABI libraries",
        candidates=(("cmake", ()),),
        engine_key="cmake",
        winget_id="Kitware.CMake",
        registry_hints=("CMake",),
        common_exes=("cmake.exe",),
        installers={
            "windows": {"user": (_winget("Kitware.CMake", "user"),),
                        "global": (_winget("Kitware.CMake", "global"),)},
            "linux": {"user": (InstallStep(("python3", "-m", "pip", "install", "--user", "cmake")),),
                      "global": (_apt("cmake"),)},
            "darwin": {"user": (_brew("cmake"),), "global": (_brew("cmake"),)},
        },
    )
    ninja = Requirement(
        key="ninja", label="ninja", exe="ninja", kind="build",
        why="fast build backend for C/C++ projects",
        candidates=(("ninja", ()),),
        engine_key="ninja",
        winget_id="Ninja-build.Ninja",
        registry_hints=("Ninja",),
        common_exes=("ninja.exe",),
        installers={
            "windows": {"user": (_winget("Ninja-build.Ninja", "user"),),
                        "global": (_winget("Ninja-build.Ninja", "global"),)},
            "linux": {"user": (InstallStep(("python3", "-m", "pip", "install", "--user", "ninja")),),
                      "global": (_apt("ninja-build"),)},
            "darwin": {"user": (_brew("ninja"),), "global": (_brew("ninja"),)},
        },
    )
    node = Requirement(
        key="node", label="node", exe="node", kind="runtime",
        why="needed for JS/TS projects and some skill tooling",
        candidates=(("node", ()),),
        engine_key="node",
        winget_id="OpenJS.NodeJS",
        registry_hints=("Node.js",),
        common_exes=("node.exe",),
        installers={
            "windows": {"user": (_winget("OpenJS.NodeJS", "user"),),
                        "global": (_winget("OpenJS.NodeJS", "global"),)},
            "linux": {"user": (_manual("Install node with nom or your distro package manager."),),
                      "global": (_apt("nodejs"),)},
            "darwin": {"user": (_brew("node"),), "global": (_brew("node"),)},
        },
    )
    go = Requirement(
        key="go", label="go", exe="go", kind="runtime",
        why="Go modules and the Go toolchain", version_args=("version",),
        candidates=(("go", ()),),
        engine_key="go",
        winget_id="GoLang.Go",
        registry_hints=("Go",),
        common_exes=("go.exe",),
        installers={
            "windows": {"user": (_winget("GoLang.Go", "user"),),
                        "global": (_winget("GoLang.Go", "global"),)},
            "linux": {"user": (_manual("Install Go from https://go.dev/dl/."),),
                      "global": (_apt("golang-go"),)},
            "darwin": {"user": (_brew("go"),), "global": (_brew("go"),)},
        },
    )
    uv = Requirement(
        key="uv", label="uv", exe="uv", kind="python",
        why="fast Python package installer/resolver used by the --dev profile",
        candidates=(("uv", ()),),
        engine_key="uv",
        winget_id="astral-sh.uv",
        registry_hints=("uv",),
        common_exes=("uv.exe",),
        installers={
            "windows": {"user": (_winget("astral-sh.uv", "user"),),
                        "global": (_winget("astral-sh.uv", "global"),)},
            "linux": {"user": (InstallStep(("python3", "-m", "pip", "install", "--user", "uv")),),
                      "global": (InstallStep(("python3", "-m", "pip", "install", "uv")),)},
            "darwin": {"user": (_brew("uv"),), "global": (_brew("uv"),)},
        },
    )
    cargo = Requirement(
        key="cargo", label="cargo", exe="cargo", kind="runtime",
        why="Rust crates and the Rust toolchain",
        candidates=(("cargo", ()),),
        winget_id="Rustlang.Rustup",
        registry_hints=("Rust", "Cargo"),
        common_exes=("cargo.exe", "rustc.exe"),
        installers={
            "windows": {"user": (_manual("Install rustup from https://rustup.rs."),),
                        "global": (_manual("Install rustup from https://rustup.rs."),)},
            "linux": {"user": (_manual("Install rustup from https://rustup.rs."),),
                      "global": (_apt("cargo"),)},
            "darwin": {"user": (_manual("Install rustup from https://rustup.rs."),),
                       "global": (_brew("rust"),)},
        },
    )
    out = {req.key: req for req in (py, git, curl, pip, cmake, ninja, node, go, uv, cargo)}
    return out


#: Tools scanned by default. Optional ones are reported but not auto-installed
#: unless the user asks for them explicitly (or selects them interactively).
CORE = ("python", "git", "curl", "pip")
OPTIONAL = ("cmake", "ninja", "node", "go", "uv", "cargo")


# ---------------------------------------------------------------------------
# Scan & plan
# ---------------------------------------------------------------------------

def detect(req: Requirement, *, simulate_fresh: bool = False) -> dict[str, Any]:
    """Detect one requirement. A frozen nupm.exe never counts as Python."""
    found: tuple[str, tuple[str, ...]] | None = None
    version: tuple[int, ...] = ()
    if req.key == "python":
        # A name on PATH is not enough. Skip WindowsApps stubs, broken `py`
        # launchers, old interpreters and aliases that fail, trying `python`,
        # `python3` and `py -3` before reporting anything.
        result = None if simulate_fresh else find_python(
            candidates=req.candidates,
            version_args=req.version_args,
            min_version=req.min_version,
        )
        if result is not None:
            exe, prefix, version = result
            found = (exe, prefix)
    else:
        if not simulate_fresh:
            for candidate in req.candidates:
                found = _which(candidate)
                if found:
                    break
        # Fallback: not on PATH — check winget, Windows uninstall registry,
        # and common Program Files locations so already-installed tools
        # aren't reported as missing. Skipped under pytest so monkeypatched
        # _which() results stay authoritative.
        fallback = False
        if not found and not simulate_fresh and not _RUNNING_UNDER_PYTEST:
            if sys.platform.startswith("win") and req.winget_id:
                if _winget_installed(req.winget_id):
                    found = (req.winget_id, ())
                    fallback = True
            if not found and sys.platform.startswith("win") and req.registry_hints:
                if _winreg_installed(req.registry_hints):
                    found = (req.label, ())
                    fallback = True
            if not found and req.common_exes and _common_path_installed(req.common_exes):
                found = (req.common_exes[0], ())
                fallback = True
        if found:
            exe, prefix = found
            # Fallback-detected tools (winget IDs, registry matches, common
            # exe names) aren't real executable paths — don't try to run them
            # for version detection. Mark as installed with unknown version.
            if not fallback:
                text = _run((exe, *prefix, *req.version_args))
                version = parse_version(text)
    need = req.min_version if req.key == "python" else ()
    info: dict[str, Any] = {
        "key": req.key, "label": req.label, "kind": req.kind,
        "installed": found is not None, "path": found[0] if found else "",
        "prefix": list(found[1]) if found else [],
        "version": version_text(version) if version else "",
        "ok": bool(found) and (not need or (bool(version) and version >= need)),
        "required": req.required, "why": req.why,
    }
    if not found and not info.get("installed") and req.key == "python" and is_frozen():
        # A frozen executable embeds Python, but it is not a usable interpreter.
        info["note"] = ("nupm is running from a bundled executable; no standalone "
                        "Python 3.10+ was found on PATH")
    return info


def scan(only: Iterable[str] | None = None, *, include_optional: bool = True,
         simulate_fresh: bool = False) -> dict[str, dict[str, Any]]:
    """Probe the host. ``simulate_fresh`` pretends every tool is missing."""
    catalog = requirements()
    keys = list(only) if only is not None else (list(CORE) + (list(OPTIONAL) if include_optional else []))
    result: dict[str, dict[str, Any]] = {}
    for key in keys:
        req = catalog.get(key.strip())
        if req is not None:
            result[key] = detect(req, simulate_fresh=simulate_fresh)
    return result


def build_plan(
    found: dict[str, dict[str, Any]], *, scope: str = "user",
    platform: str | None = None, include_optional: bool = False,
) -> list[Action]:
    """Turn a scan result into an ordered, executable-free action list."""
    catalog = requirements()
    plat = platform or platform_key()
    actions: list[Action] = []
    for key, info in found.items():
        req = catalog.get(key)
        if req is None:
            continue
        if not info.get("installed"):
            steps = req.steps_for(plat, scope)
            actions.append(Action(
                key=key, label=req.label, kind="install", current="missing",
                wanted="present", reason=req.why, steps=steps,
                required=req.required,
            ))
            continue
        if not info.get("ok"):
            steps = req.steps_for(plat, scope)
            actions.append(Action(
                key=key, label=req.label, kind="upgrade",
                current=info.get("version") or "unknown",
                wanted=f">={version_text(req.min_version)}" if req.min_version else "current",
                reason=req.why, steps=steps, required=req.required,
            ))
        elif include_optional and not req.required:
            actions.append(Action(
                key=key, label=req.label, kind="optional",
                current=info.get("version") or "present", wanted="present",
                reason=req.why, steps=(), required=False,
            ))
    actions.sort(key=lambda a: (not a.required, a.kind != "upgrade", a.label))
    return actions


# ---------------------------------------------------------------------------
# Applying fixes
# ---------------------------------------------------------------------------

def is_admin() -> bool:
    if sys.platform.startswith("win"):
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _elevation_failure_message(ret: int, label: str, argv: tuple[str, ...]) -> str:
    """Human guidance for a failed ShellExecuteW elevation attempt."""
    what = label or shlex.join(argv)
    if ret == 5:
        return (f"elevation declined for {what}: the UAC prompt was "
                "cancelled or denied. Approve it to continue, or re-run "
                "this command from an elevated terminal.")
    return (f"elevation failed for {what}: ShellExecuteW returned {ret} "
            "(5 = declined, 2/3 = executable not found)")


def elevate_and_run(argv: tuple[str, ...], *, label: str = "",
                    timeout: float = 300.0) -> int:
    """Run ``argv`` with elevated privileges, re-launching as admin if needed.

    On Windows this uses ``ShellExecuteW`` with the ``runas`` verb so the user
    gets a UAC prompt for the specific high-risk operation. On POSIX it falls
    back to ``sudo`` when available. Returns the child process exit code.
    """
    from . import ux

    if sys.platform.startswith("win"):
        import ctypes
        from ctypes import wintypes

        if not argv:
            ux.error("elevation required but no command was given")
            return 1
        # ShellExecuteW launches *argv[0]* with the rest as parameters.
        # (Previously sys.executable was launched with argv quoted after it,
        # so an elevated `winget install ...` asked Python to open a file
        # named "winget".) Resolve bare names (winget, choco) to real paths.
        try:
            exe = shutil.which(argv[0]) or argv[0]
        except Exception:
            # shutil.which can itself fail in odd embeddings (e.g. a POSIX
            # interpreter reporting win32); the bare name still resolves
            # through ShellExecute's own search path.
            exe = argv[0]
        params = subprocess.list2cmdline(list(argv[1:]))
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        ret = ctypes.windll.shell32.ShellExecuteW(
            wintypes.HWND(hwnd), "runas", exe, params, None, 1)
        if int(ret) <= 32:
            ux.error(_elevation_failure_message(int(ret), label, argv))
            return 1
        # Elevated process runs detached; we can't easily get its exit code.
        # Return 0 to indicate the elevation request was accepted.
        ux.note(f"  elevated: {label or shlex.join(argv)}")
        return 0
    sudo = shutil.which("sudo")
    if sudo:
        try:
            proc = subprocess.run([sudo, *argv], check=False, timeout=timeout)
            return proc.returncode
        except subprocess.TimeoutExpired:
            ux.error(f"elevated command timed out after {timeout}s: {label or shlex.join(argv)}")
            return 1
    ux.error(f"elevation required for {label or shlex.join(argv)} "
             f"but not running as admin and no sudo available — "
             f"re-run with sudo, or drop --global to install per-user")
    return 1


def _prepare(step: InstallStep, scope: str) -> tuple[tuple[str, ...], bool]:
    """Return (argv, needs_elevation) for a step under the given scope."""
    if not step.command:
        return (), False
    elevated = step.requires_admin or scope == "global"
    argv = step.command
    if elevated and not is_admin():
        if shutil.which("sudo"):
            argv = ("sudo", *argv)
        else:
            return argv, True
    return argv, False


def steps_for_version(req: Requirement, platform: str, scope: str,
                      version: str = "") -> tuple[InstallStep, ...]:
    """Install steps for a requirement, pinned to ``version`` when requested."""
    steps = req.steps_for(platform, scope)
    if not version:
        return steps
    pinned: list[InstallStep] = []
    for step in steps:
        command = list(step.command)
        note = step.note
        if command and command[0] == "winget":
            if "--version" not in command:
                command += ["--version", version]
            if req.key == "python" and "--id" in command:
                index = command.index("--id") + 1
                parts = version.split(".")
                if len(parts) >= 2:
                    command[index] = f"Python.Python.{parts[0]}.{parts[1]}"
        elif command and command[0] == "choco":
            command += [f"--version={version}"]
        elif not command and note:
            note = f"{note} (requested version {version})"
        pinned.append(InstallStep(tuple(command), note=note,
                                  requires_admin=step.requires_admin,
                                  engine_key=step.engine_key,
                                  version=version if step.engine_key else ""))
    return tuple(pinned)


def apply_plan(
    actions: Iterable[Action], *, yes: bool = False, scope: str = "user",
    dry_run: bool = False, confirm: Any = None, progress: Any = None,
    step_timeout: float = 300.0,
) -> dict[str, Any]:
    """Apply a plan. ``confirm`` defaults to :func:`nupm.ux.confirm`.

    ``step_timeout`` is the per-step subprocess timeout in seconds
    (default: 300s / 5 min) so a hung installer can't block ``nupm setup``
    forever.
    """
    from . import ux  # imported lazily so onboarding works from a frozen exe

    ask = confirm or ux.confirm
    result: dict[str, Any] = {"applied": [], "skipped": [], "failed": [], "scope": scope}
    planned = sum(len(action.steps) for action in actions)
    completed = 0
    if progress:
        progress(0, planned)
    for action in actions:
        if action.kind == "optional" or not action.steps:
            continue
        detail = f"{action.kind} {action.label}"
        if action.current != "missing":
            detail += f" ({action.current} -> {action.wanted})"
        if dry_run:
            result["applied"].append({"key": action.key, "dry_run": True})
            continue
        if not yes and not ask(f"{detail}?"):
            result["skipped"].append(action.key)
            continue
        for step in action.steps:
            if step.engine_key:
                from . import engine

                try:
                    installed_info = engine.install(step.engine_key, step.version,
                                                    scope=scope)
                    result["applied"].append(action.key)
                    engine_bin = str(engine.bin_dir(scope))
                    if engine_bin not in os.environ.get("PATH", ""):
                        os.environ["PATH"] = engine_bin + os.pathsep + os.environ.get("PATH", "")
                    ux.note(f"  installed {step.engine_key}@{installed_info['version']} "
                            f"-> {installed_info['root']}")
                except Exception as exc:
                    result["failed"].append({"key": action.key, "error": str(exc)})
                    ux.warn(f"engine install failed for {step.engine_key}: {exc}")
                completed += 1
                if progress:
                    progress(completed, planned)
                continue
            if not step.command:
                ux.note(f"  manual: {step.note}")
                result["skipped"].append(action.key)
                completed += 1
                if progress:
                    progress(completed, planned)
                continue
            argv, needs_admin = _prepare(step, scope)
            if needs_admin and not is_admin():
                ux.warn(f"elevation required for {action.label}; requesting admin...")
                code = elevate_and_run(argv, label=step.display)
                completed += 1
                if progress:
                    progress(completed, planned)
                if code != 0:
                    result["failed"].append({"key": action.key, "code": code})
                    ux.warn(f"elevated command failed for {step.display}")
                else:
                    result["applied"].append(action.key)
                    refresh_path()
                continue
            # Already admin (or no elevation needed): run directly below.
            ux.note(f"  -> {shlex.join(argv)}")
            try:
                proc = subprocess.run(list(argv), check=False,
                                      timeout=step_timeout)
            except subprocess.TimeoutExpired:
                result["failed"].append({"key": action.key, "error": "timeout"})
                ux.warn(f"{detail} timed out after {step_timeout}s")
                completed += 1
                if progress:
                    progress(completed, planned)
                break
            except OSError as exc:
                result["failed"].append({"key": action.key, "error": str(exc)})
                ux.warn(f"could not {detail}: {exc}")
                completed += 1
                if progress:
                    progress(completed, planned)
                break
            if proc.returncode != 0:
                result["failed"].append({"key": action.key, "code": proc.returncode})
                ux.warn(f"command failed with exit code {proc.returncode}: {step.display}")
                completed += 1
                if progress:
                    progress(completed, planned)
                break
            result["applied"].append(action.key)
            refresh_path()
            completed += 1
            if progress:
                progress(completed, planned)
    return result


# ---------------------------------------------------------------------------
# Global registration
# ---------------------------------------------------------------------------

def bin_dir(scope: str = "user") -> Path:
    if sys.platform.startswith("win"):
        root = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) if scope == "global" \
            else Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return root / "Novium" / "bin"
    if scope == "global":
        return Path("/usr/local/bin")
    return Path.home() / ".local" / "bin"


def install_dir(scope: str = "user") -> Path:
    if sys.platform.startswith("win"):
        root = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) if scope == "global" \
            else Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return root / "Novium" / "NUPM"
    if scope == "global":
        return Path("/usr/local/lib/novium")
    return Path.home() / ".novium" / "nupm"


def path_entries() -> list[str]:
    return [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]


def is_on_path(directory: Path) -> bool:
    target = str(directory).lower() if sys.platform.startswith("win") else str(directory)
    for entry in path_entries():
        current = entry.strip('"').lower() if sys.platform.startswith("win") else entry.strip('"')
        if os.path.normpath(current) == os.path.normpath(target):
            return True
    return False


def _windows_add_path(directory: Path, scope: str) -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        if scope == "global":
            root = winreg.HKEY_LOCAL_MACHINE  # type: ignore[attr-defined]
            sub = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
        else:
            root = winreg.HKEY_CURRENT_USER  # type: ignore[attr-defined]
            sub = "Environment"
        with winreg.OpenKey(root, sub, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:  # type: ignore[attr-defined]
            try:
                current, kind = winreg.QueryValueEx(key, "Path")  # type: ignore[attr-defined]
            except FileNotFoundError:
                current, kind = "", winreg.REG_EXPAND_SZ  # type: ignore[attr-defined]
            parts = [p for p in str(current).split(";") if p.strip()]
            target = str(directory)
            if any(p.strip('"').lower() == target.lower() for p in parts):
                return True
            parts.append(target)
            winreg.SetValueEx(key, "Path", 0, kind or winreg.REG_EXPAND_SZ, ";".join(parts))  # type: ignore[attr-defined]
        _broadcast_setting_change()
        return True
    except OSError:
        return False


def _broadcast_setting_change() -> None:
    """Tell already-open Windows shells to re-read the PATH environment."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        from ctypes import wintypes

        send = ctypes.windll.user32.SendMessageTimeoutW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                         wintypes.LPCWSTR, wintypes.UINT, wintypes.UINT,
                         ctypes.POINTER(wintypes.DWORD)]
        send.restype = wintypes.LPARAM
        result = wintypes.DWORD()
        send(0xFFFF, 0x001A, 0, "Environment", 2, 2000, ctypes.byref(result))
    except Exception:
        pass


def _posix_add_path(directory: Path, scope: str) -> bool:
    if scope == "global":
        target = Path("/etc/profile.d/novium.sh")
        line = f'export PATH="{directory}:$PATH"\n'
    else:
        target = Path.home() / ".profile"
        line = f'export PATH="{directory}:$PATH"\n'
    try:
        existing = target.read_text(encoding="utf-8") if target.is_file() else ""
        if str(directory) in existing:
            return True
        if scope == "global" and not is_admin():
            if shutil.which("sudo"):
                subprocess.run(("sudo", "sh", "-c",
                                f"printf '%s' '{line}' > {target}"), check=False)
                return True
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"\n# Added by nupm setup\n{line}")
        return True
    except OSError:
        return False


def add_to_path(directory: Path, scope: str = "user") -> bool:
    if sys.platform.startswith("win"):
        return _windows_add_path(directory, scope)
    return _posix_add_path(directory, scope)


def refresh_path() -> None:
    """Re-read the persisted PATH after an install so later steps see new tools.

    On a fresh PC the first fix is often Python; the next step (`pip`, `uv`,
    `cmake`) would otherwise still fail because the current process has the old
    PATH. Windows reads the registry again; POSIX prepends common locations.
    """
    if sys.platform.startswith("win"):
        try:
            import winreg

            root = winreg.HKEY_LOCAL_MACHINE if is_admin() else winreg.HKEY_CURRENT_USER
            sub = (r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
                   if root == winreg.HKEY_LOCAL_MACHINE else "Environment")
            with winreg.OpenKey(root, sub) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
            current = os.environ.get("PATH", "")
            for part in reversed(str(value).split(";")):
                if part and part.lower() not in current.lower():
                    current = part + os.pathsep + current
            os.environ["PATH"] = current
        except (OSError, ImportError):
            pass
    else:
        current = os.environ.get("PATH", "")
        for candidate in (Path.home() / ".local" / "bin", Path("/usr/local/bin")):
            if candidate.is_dir() and str(candidate) not in current.split(os.pathsep):
                current = os.pathsep.join([str(candidate), current])
        os.environ["PATH"] = current


def _which_quiet(name: str) -> str | None:
    """shutil.which that never raises (e.g. sys.platform spoofed to win32
    on a POSIX build leaves shutil._winapi as None and which() raises
    AttributeError instead of returning None)."""
    try:
        return shutil.which(name)
    except (AttributeError, OSError):
        return None


def _powershell_exe() -> str:
    return _which_quiet("powershell") or _which_quiet("pwsh") or "powershell"


def powershell_execution_policy() -> str:
    if not sys.platform.startswith("win"):
        return "n/a"
    exe = _powershell_exe()
    text = _run((exe, "-NoProfile", "-Command", "Get-ExecutionPolicy"))
    return text.strip().splitlines()[0].strip() if text.strip() else "unknown"


def _set_powershell_policy() -> bool:
    exe = _powershell_exe()
    try:
        proc = subprocess.run(
            (exe, "-NoProfile", "-Command",
             "Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser -Force"),
            check=False, capture_output=True, text=True,
        )
        return proc.returncode == 0
    except OSError:
        return False


def _python_command() -> tuple[str, tuple[str, ...]]:
    """Return a working Python command, preferring `python`, then `python3`, `py`."""
    return python_interpreter()


def _entrypoints() -> tuple[Path | None, Path | None]:
    """Return (nupm entry, novium entry) — EXEs when frozen, source otherwise."""
    here = Path(sys.executable).resolve()
    if is_frozen():
        nupm_exe = here
        novium_exe = here.with_name("novium.exe" if sys.platform.startswith("win") else "novium")
        return (nupm_exe if nupm_exe.is_file() else None,
                novium_exe if novium_exe.is_file() else None)
    root = Path(__file__).resolve().parent.parent
    return (root / "novium-upm.py", root / "novium.py")


def write_launchers(directory: Path, scope: str = "user") -> list[Path]:
    """Create nupm/novium launchers that work without relying on a bare name."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    nupm_entry, novium_entry = _entrypoints()
    windows = sys.platform.startswith("win")
    pairs = (("nupm", nupm_entry, "novium-upm.py"),
             ("novium", novium_entry, "novium.py"),
             ("novium-upm", nupm_entry, "novium-upm.py"))
    if windows:
        for name, entry, _script in pairs:
            if entry is None:
                continue
            if entry.suffix.lower() == ".exe":
                target = directory / f"{name}.exe"
                if entry.resolve() != target.resolve():
                    shutil.copy2(entry, target)
                written.append(target)
                for suffix, body in (
                    (".cmd", f'@echo off\r\n"{target}" %*\r\nexit /b %ERRORLEVEL%\r\n'),
                    (".ps1", f'& "{target}" @args\r\nexit $LASTEXITCODE\r\n'),
                ):
                    path = directory / f"{name}{suffix}"
                    path.write_text(body, encoding="utf-8")
                    written.append(path)
            else:
                exe, prefix = _python_command()
                # Build "py" -3 "script.py", not "-3 "py" "script.py"; the
                # interpreter must come first.
                invocation = f'"{exe}"' + (" " + " ".join(prefix) if prefix else "")
                for suffix, body in (
                    (".cmd", f'@echo off\r\n{invocation} "{entry}" %*\r\nexit /b %ERRORLEVEL%\r\n'),
                    (".ps1", f'& {invocation} "{entry}" @args\r\nexit $LASTEXITCODE\r\n'),
                ):
                    path = directory / f"{name}{suffix}"
                    path.write_text(body, encoding="utf-8")
                    written.append(path)
    else:
        exe, prefix = _python_command()
        prefix_text = (" " + " ".join(prefix)) if prefix else ""
        for name, entry, _script in pairs:
            if entry is None:
                continue
            path = directory / name
            path.write_text(
                f"#!/usr/bin/env bash\nexec {exe}{prefix_text} {shlex.quote(str(entry))} \"$@\"\n",
                encoding="utf-8",
            )
            path.chmod(0o755)
            written.append(path)
    return written


def install_shell_profiles(shells: Iterable[str], *, scope: str = "user") -> list[Path]:
    """Install the managed nupm shell snippets into the requested profiles."""
    from . import shell

    written: list[Path] = []
    for name in shells:
        name = name.strip().lower()
        if name not in shell.SHELLS:
            continue
        try:
            snippet = shell.render(name, root=None)
            target = shell.default_profile(name)
            written.append(shell.install(snippet, target))
        except OSError:
            continue
    return written


def default_shells() -> tuple[str, ...]:
    if sys.platform.startswith("win"):
        return ("powershell", "pwsh")
    return ("bash", "zsh")


def register(
    *, scope: str = "user", shells: Iterable[str] | None = None,
    yes: bool = False, dry_run: bool = False, confirm: Any = None,
) -> dict[str, Any]:
    """Install launchers, persist PATH, fix PowerShell policy and verify."""
    from . import ux

    ask = confirm or ux.confirm
    chosen = tuple(shells) if shells is not None else default_shells()
    info: dict[str, Any] = {
        "scope": scope, "bin_dir": str(bin_dir(scope)),
        "launchers": [], "profiles": [], "path": False,
        "policy": "", "verified": False,
    }
    if dry_run:
        return info
    if not yes and not ask(f"register nupm globally ({scope})?"):
        return info

    info["launchers"] = [str(p) for p in write_launchers(bin_dir(scope), scope)]
    info["path"] = add_to_path(bin_dir(scope), scope)
    os.environ["PATH"] = os.pathsep.join([str(bin_dir(scope)), *path_entries()])

    policy = powershell_execution_policy()
    info["policy"] = policy
    if (sys.platform.startswith("win")
            and ("powershell" in chosen or "pwsh" in chosen)
            and policy.lower() in ("restricted", "all signed")
            and (yes or ask("allow local PowerShell scripts (RemoteSigned for this user)?"))):
        info["policy"] = "remotesigned" if _set_powershell_policy() else policy
    info["profiles"] = [str(p) for p in install_shell_profiles(chosen, scope=scope)]

    launcher = bin_dir(scope) / ("nupm.cmd" if sys.platform.startswith("win") else "nupm")
    if launcher.is_file():
        try:
            proc = subprocess.run((str(launcher), "--version"), check=False,
                                  capture_output=True, text=True, timeout=20)
            info["verified"] = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    return info


# ---------------------------------------------------------------------------
# One-shot orchestration used by `nupm setup`
# ---------------------------------------------------------------------------

def run_setup(
    *, scope: str = "user", only: Iterable[str] | None = None,
    include_optional: bool = False, yes: bool = False, dry_run: bool = False,
    no_register: bool = False, shells: Iterable[str] | None = None,
    simulate_fresh: bool = False, progress: Any = None,
    step_timeout: float = 300.0,
) -> dict[str, Any]:
    found = scan(only=only, include_optional=include_optional,
                 simulate_fresh=simulate_fresh)
    plan = build_plan(found, scope=scope, include_optional=include_optional)
    applied = apply_plan(plan, yes=yes, scope=scope, dry_run=dry_run,
                         progress=progress, step_timeout=step_timeout)
    registered: dict[str, Any] = {}
    if not no_register:
        registered = register(scope=scope, shells=shells, yes=yes, dry_run=dry_run)
    serializable_plan = [
        {**action.__dict__, "steps": [step.display for step in action.steps]}
        for action in plan
    ]
    return {"scan": found, "plan": serializable_plan,
            "applied": applied, "registered": registered}
