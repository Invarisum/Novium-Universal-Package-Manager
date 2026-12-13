"""Generate shell-init snippets that put Novium commands and env under control.

PowerShell resolves commands as alias > function > cmdlet > external script >
application. A function named ``nupm`` therefore wins over the ``nupm.exe`` /
``nupm.ps1`` shim on PATH, which is how the generated snippet takes control.
Environment variables cannot be shadowed the same way, so the snippet owns
their *values* instead and exposes small helpers to list/set/clear them.

Usage::

    nupm shell init powershell                # print the snippet
    nupm shell init powershell --install      # append it to $PROFILE
    nupm shell init pwsh --env NOVIUM_TARGET=novium_n1 --install
    nupm shell init bash >> ~/.bashrc
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path

SHELLS = ("powershell", "pwsh", "bash", "zsh")
BEGIN = "# >>> nupm shell init >>>"
END = "# <<< nupm shell init <<<"

SHIMS = ("nupm", "novium", "novium-upm")

#: Documented knobs, emitted as comments so users know what they can control.
ENV_KNOBS = (
    "NOVIUM_HOME",
    "NOVIUM_CACHE_DIR",
    "NOVIUM_RUNTIMES_DIR",
    "NOVIUM_CONFIG",
    "NOVIUM_REGISTRY",
    "NOVIUM_TARGET",
    "NOVIUM_PLATFORM",
    "NOVIUM_OFFLINE",
    "NOVIUM_FROZEN",
    "NOVIUM_JOBS",
    "NOVIUM_TROLL",
    "NOVIUM_MAX_DOWNLOAD_BYTES",
)


def _ps_q(value: str) -> str:
    """Single-quote a value for PowerShell (apostrophes are doubled)."""
    return "'" + str(value).replace("'", "''") + "'"


def _sh_q(value: str) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


def discover_root(start: Path | None = None) -> Path | None:
    """Find a source checkout (novium.py + novium-upm.py) near ``start``."""
    current = (start or Path.cwd()).resolve()
    for base in (current, *current.parents):
        if (base / "novium.py").is_file() and (base / "novium-upm.py").is_file():
            return base
    return None


def resolve_root(explicit: str = "") -> Path | None:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("NOVIUM_HOME", "").strip()
    if env and Path(env).expanduser().is_dir():
        return Path(env).expanduser().resolve()
    return discover_root()


_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_env_assignment(item: str) -> tuple[str, str]:
    """Parse ``NAME=VALUE``; reject anything that is not a shell var name."""
    name, sep, value = item.partition("=")
    name = name.strip()
    if not _ENV_NAME_RE.match(name):
        raise ValueError(f"invalid --env assignment (expected NAME=VALUE): {item!r}")
    return name, value if sep else ""


def _env_items(envs: Iterable[str], root: Path | None) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    if root is not None:
        items.append(("NOVIUM_HOME", str(root)))
    for item in envs:
        items.append(parse_env_assignment(item))
    # Deduplicate, keeping the last value (later --env wins).
    out: dict[str, str] = {}
    for key, value in items:
        out[key] = value
    return list(out.items())


def _default_python() -> str:
    """Pick a Python interpreter that actually exists.

    Prefer the interpreter currently running NUPM. On Windows that can be a
    real ``python.exe`` reached through the ``py`` launcher even when no bare
    ``python`` command is on PATH. Then try ``python``, ``python3`` and ``py``.
    """
    exe = sys.executable
    if exe and not getattr(sys, "frozen", False) and Path(exe).is_file():
        return exe
    for name in ("python", "python3", "py"):
        found = shutil.which(name)
        if found:
            return found
    return "python"


def _python_parts(python: str) -> tuple[str, list[str]]:
    """Split ``--python`` into an executable and optional launcher flags.

    Windows PCs with only the ``py`` launcher need e.g. ``py -3.13``; treating
    the whole string as one executable produced a broken shell profile. An
    empty value auto-detects a working interpreter instead of assuming
    ``python`` is on PATH.
    """
    parts = str(python).split()
    if not parts:
        return _python_parts(_default_python())
    exe = parts[0]
    if len(parts) == 1 and not Path(exe).exists():
        found = shutil.which(exe)
        if found:
            exe = found
    return exe, parts[1:]


def _python_command(python: str, target: str, *, posix: bool) -> str:
    exe, prefix = _python_parts(python)
    quote = _sh_q if posix else _ps_q
    pieces = [quote(exe), *(quote(part) for part in prefix), quote(target)]
    return " ".join(pieces)


def _daemon_autostart(posix: bool) -> list[str]:
    """Start the persistent server once per shell so commands stay <100 ms.

    Only tries to start the daemon when no state file exists yet, avoiding the
    Python import overhead on every shell startup when the daemon is already
    running. The start itself is fire-and-forget (no waiting for readiness).
    """
    state = '"$env:TEMP\\novium-daemon.txt"'
    if posix:
        state = "'${TMPDIR:-/tmp}/novium-daemon.txt'"
        return [
            "",
            "# Keep short commands fast: start the persistent daemon in background.",
            f'[ -z "${{NOVIUM_NO_AUTODAEMON:-}}" ] && [ ! -f {state} ] && nupm daemon start >/dev/null 2>&1 || true',
        ]
    return [
        "",
        "# Keep short commands fast: start the persistent daemon in background.",
        f"if (-not $env:NOVIUM_NO_AUTODAEMON -and -not (Test-Path {state} -ErrorAction SilentlyContinue)) {{ nupm daemon start *> $null }}",
    ]


def _header(shell: str, root: Path | None) -> list[str]:
    mode = f"checkout {root}" if root else "installed PATH shims"
    return [
        BEGIN,
        "# Managed by nupm - re-run `nupm shell init <shell>` after upgrades.",
        f"# Mode: {mode}",
        "# To remove: delete everything between the >>> / <<< markers.",
        "",
    ]


def render_powershell(envs: Iterable[str] = (), root: Path | None = None,
                      python: str = "") -> str:
    lines = _header("powershell", root)
    lines += [
        "# --- environment: the $env: knobs NUPM reads --------------------------",
    ]
    for key, value in _env_items(envs, root):
        lines.append(f"$env:{key} = {_ps_q(value)}")
    lines += [
        "# Other supported knobs (uncomment to override):",
        *[f"# $env:{name} = ''" for name in ENV_KNOBS],
        "",
        "function global:Novium-Env-List {",
        "    Get-ChildItem Env:NOVIUM_* | Sort-Object Name | Format-Table -AutoSize",
        "}",
        "function global:Novium-Env-Set {",
        "    param([Parameter(Mandatory=$true)][string]$Name,",
        "          [Parameter(Mandatory=$true)][AllowEmptyString()][string]$Value)",
        "    Set-Item -Path ('Env:' + $Name) -Value $Value",
        "}",
        "function global:Novium-Env-Clear {",
        "    param([Parameter(Mandatory=$true)][string]$Name)",
        "    Remove-Item -Path ('Env:' + $Name) -ErrorAction SilentlyContinue",
        "}",
        "function global:Novium-Path-Add {",
        "    param([Parameter(Mandatory=$true)][string]$Dir)",
        "    if ($env:Path -split ';' -notcontains $Dir) {",
        "        $env:Path = $Dir + ';' + $env:Path",
        "    }",
        "}",
        "function global:Novium-Which {",
        "    param([string]$Name = 'nupm')",
        "    Get-Command $Name -All | Format-Table Name, CommandType, Source -AutoSize",
        "}",
        "",
        "# --- other PowerShell controls (uncomment to enable) -------------------",
        "# $PSDefaultParameterValues['*:Encoding'] = 'utf8'",
        "# Set-Alias -Name ll -Value Get-ChildItem -Force",
        "# Remove-Item Alias:cd -Force   # un-shadow Set-Location",
        "",
        "# --- shim overrides: functions beat executables in PowerShell ----------",
    ]

    if root is not None:
        entry = {"nupm": "novium-upm.py", "novium": "novium.py",
                 "novium-upm": "novium-upm.py"}
        for name, script in entry.items():
            target = root / script
            cmd = _python_command(python, str(target), posix=False)
            lines += [
                f"function global:{name} {{",
                f"    & {cmd} @args",
                "}",
            ]
    else:
        for name in SHIMS:
            lines += [
                f"function global:{name} {{",
                f"    $real = Get-Command {name} -All | Where-Object {{",
                "        $_.CommandType -in @('Application','ExternalScript')",
                "    } | Select-Object -First 1",
                f"    if (-not $real) {{ Write-Error '{name}: no shim found on PATH'; return 1 }}",
                "    & $real.Source @args",
                "}",
            ]

    lines += _daemon_autostart(posix=False)
    lines += ["", END]
    return "\n".join(lines) + "\n"


def render_posix(envs: Iterable[str] = (), root: Path | None = None,
                 python: str = "") -> str:
    lines = _header("posix", root)
    lines += ["# --- environment --------------------------------------------------------"]
    for key, value in _env_items(envs, root):
        lines.append(f"export {key}={_sh_q(value)}")
    lines += [
        "# Other supported knobs (uncomment to override):",
        *[f"# export {name}=''" for name in ENV_KNOBS],
        "",
        "novium_env_list() { env | grep '^NOVIUM_' | sort; }",
        "novium_env_set() { export \"$1=$2\"; }",
        "novium_env_clear() { unset \"$1\"; }",
        "novium_path_add() {",
        "    case \":$PATH:\" in *\":$1:\"*) ;; *) PATH=\"$1:$PATH\"; export PATH ;; esac",
        "}",
        "",
        "# --- shim overrides: shell functions beat PATH executables ------------",
    ]
    if root is not None:
        entry = {"nupm": "novium-upm.py", "novium": "novium.py",
                 "novium-upm": "novium-upm.py"}
        for name, script in entry.items():
            cmd = _python_command(python, str(root / script), posix=True)
            lines.append(f"{name}() {{ {cmd} \"$@\"; }}")
    else:
        for name in SHIMS:
            lines.append(f"{name}() {{ command {name} \"$@\"; }}")
    lines += _daemon_autostart(posix=True)
    lines += ["", END]
    return "\n".join(lines) + "\n"


def render(shell: str, envs: Iterable[str] = (), root: Path | None = None,
           python: str = "") -> str:
    if root is not None and any(ch in str(root) for ch in "\r\n"):
        raise ValueError("root path must not contain newlines")
    if any(ch in str(python) for ch in "\r\n"):
        raise ValueError("python executable must not contain newlines")
    shell = shell.strip().lower()
    if shell in ("powershell", "pwsh"):
        return render_powershell(envs, root, python)
    if shell in ("bash", "zsh"):
        return render_posix(envs, root, python)
    raise ValueError(f"unsupported shell {shell!r}; choose from: {', '.join(SHELLS)}")


def default_profile(shell: str) -> Path:
    """Default per-user profile path for the given shell."""
    shell = shell.strip().lower()
    home = Path.home()
    if shell == "pwsh":
        return home / "Documents" / "PowerShell" / "Microsoft.PowerShell_profile.ps1"
    if shell == "powershell":
        return home / "Documents" / "WindowsPowerShell" / "profile.ps1"
    if shell == "zsh":
        return home / ".zshrc"
    return home / ".bashrc"


def install(snippet: str, profile: Path) -> Path:
    """Insert/replace the managed block in ``profile`` and return its path."""
    profile = profile.expanduser()
    existing = profile.read_text(encoding="utf-8") if profile.is_file() else ""
    if BEGIN in existing and END in existing:
        before, rest = existing.split(BEGIN, 1)
        _, after = rest.split(END, 1)
        existing = before.rstrip("\n") + "\n" + after.lstrip("\n")
    profile.parent.mkdir(parents=True, exist_ok=True)
    if existing.strip():
        existing = existing.rstrip("\n") + "\n\n"
    profile.write_text(existing + snippet, encoding="utf-8")
    return profile


PROMPT_THEMES = ("plain", "compact", "color", "minimal")


def render_prompt(name: str, runtime: str, deps: str, tools: str,
                  theme: str = "plain", *, use_color: bool = True) -> str:
    """Render a one-line shell prompt status in the requested theme."""
    theme = theme.strip().lower()
    if theme not in PROMPT_THEMES:
        raise ValueError(
            f"unknown prompt theme {theme!r}; choose from {', '.join(PROMPT_THEMES)}")
    if theme == "minimal":
        warning = "!" if deps == "stale" or tools != "ok" else ""
        return f"{name}{warning}"
    fields = [("rt", runtime), ("deps", deps), ("tools", tools)]
    if theme == "compact":
        return " ".join([name, *[f"{key}={value}" for key, value in fields]])
    text = " | ".join([name, *[f"{key}:{value}" for key, value in fields]])
    if theme == "color" and use_color and not os.environ.get("NO_COLOR"):
        cyan, green, yellow, reset = "\033[36m", "\033[32m", "\033[33m", "\033[0m"
        colored = name
        for key, value in fields:
            tone = yellow if value in ("stale", "none") or "missing" in value else green
            colored += f" | {cyan}{key}:{reset}{tone}{value}{reset}"
        return colored
    return text


__all__ = ["BEGIN", "END", "PROMPT_THEMES", "SHELLS", "default_profile",
           "discover_root", "install", "parse_env_assignment", "render",
           "render_prompt", "resolve_root"]
