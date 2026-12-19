"""Claude Code-inspired terminal theme for NUPM — stdlib only.

The visual language: a coral ``✻`` mark, compact box-drawing panels, bold
labels with dim secondary text, and a braille spinner for work in progress.
Every glyph and every escape code has a plain fallback so a blank Windows PC
(cp1252 console, NO_COLOR, redirected output) gets the same information as a
modern terminal — just without the decoration.
"""
from __future__ import annotations

import os
import sys
import threading
from collections.abc import Iterable

_FG = {
    "red": "31", "green": "32", "yellow": "33", "blue": "34",
    "magenta": "35", "cyan": "36", "white": "37", "orange": "91",
    "gray": "90",
}
_RESET = "\033[0m"


def enabled() -> bool:
    from . import ux

    return ux.color_enabled()


def unicode_ok() -> bool:
    """Whether box-drawing / braille glyphs survive the current console.

    The stream's real encoding wins over environment hints: a Windows Terminal
    session whose Python was started with a cp1252 stdout would raise
    UnicodeEncodeError the moment a ``✻`` is printed.
    """
    # Explicit opt-in overrides everything.
    if os.environ.get("NOVIUM_UNICODE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if os.environ.get("NOVIUM_NO_UNICODE", "").strip().lower() in ("1", "true", "yes", "on"):
        return False

    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "").replace("_", "")
    if "utf8" in encoding or "utf" in encoding:
        # The stream itself reports UTF-8, so Python will encode glyphs as
        # UTF-8 bytes; trust that. (The mojibake this guards against comes
        # from cp1252 streams misdetected via environment hints, handled by
        # the strict branch below.)
        return True
    # Non-UTF-8 encoding: on Windows, box-drawing only works on interactive
    # terminals where we can reconfigure to UTF-8.
    if sys.platform == "win32" and encoding:
        if not sys.stdout.isatty():
            return False
        try:
            out_reconfig = getattr(sys.stdout, "reconfigure", None)
            err_reconfig = getattr(sys.stderr, "reconfigure", None)
            if callable(out_reconfig) and callable(err_reconfig):
                out_reconfig(encoding="utf-8")
                err_reconfig(encoding="utf-8")
                sys.stdout.write("─")
                sys.stdout.flush()
                return True
        except (AttributeError, OSError, ValueError, UnicodeEncodeError):
            pass
        return False
    if encoding:
        return False
    if os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM") in ("vscode", "iTerm.app"):
        return True
    return sys.platform not in ("win32", "cygwin")


class _Glyphs:
    def __init__(self, uni: bool):
        self.star = "✻" if uni else "*"
        self.check = "✓" if uni else "v"
        self.cross = "✗" if uni else "x"
        self.warn = "⚠" if uni else "!"
        self.bullet = "●" if uni else "*"
        self.arrow = "→" if uni else "->"
        self.tl = "╭" if uni else "+"
        self.tr = "╮" if uni else "+"
        self.bl = "╰" if uni else "+"
        self.br = "╯" if uni else "+"
        self.h = "─" if uni else "-"
        self.v = "│" if uni else "|"
        self.branch = "├" if uni else "|"
        self.leaf = "└" if uni else "`"
        self.dot = "·" if uni else "-"
        self.frames = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏") if uni \
            else ("|", "/", "-", "\\")


_glyphs: _Glyphs | None = None


def g() -> _Glyphs:
    global _glyphs
    if _glyphs is None:
        _glyphs = _Glyphs(unicode_ok())
    return _glyphs


_palette_cache: tuple[tuple[str, str], dict[str, str]] | None = None


def _active_palette() -> dict[str, str]:
    """Holiday palette for today ({} outside holiday weeks / when opted out)."""
    global _palette_cache
    from . import holidays

    key = (holidays.today().isoformat(),
           os.environ.get("NOVIUM_NO_HOLIDAY", ""))
    if _palette_cache is None or _palette_cache[0] != key:
        _palette_cache = (key, holidays.palette())
    return _palette_cache[1]


def paint(text: object, color: str = "", *, bold: bool = False,
          dim: bool = False, italic: bool = False) -> str:
    value = str(text)
    if not enabled() or not value:
        return value
    codes: list[str] = []
    if bold:
        codes.append("1")
    if dim:
        codes.append("2")
    if italic:
        codes.append("3")
    if color in _FG:
        # In a holiday week generic accents wear the holiday palette.
        codes.append(_FG[_active_palette().get(color, color)])
    return f"\033[{';'.join(codes)}m{value}{_RESET}" if codes else value


def brand(text: object = None) -> str:
    if text is None:
        from . import holidays

        text = holidays.glyph() or g().star
    return paint(text, "orange", bold=True)


def code(text: object) -> str:
    """Inline command/flag styling."""
    return paint(text, "cyan")


def dim(text: object) -> str:
    return paint(text, dim=True)


def header(title: str) -> str:
    """One-line section header: ``── Title ─────────────`` (dim)."""
    rule = g().h * max(0, 60 - len(title) - 3)
    return (f" {g().h}{g().h} {paint(title, bold=True)} "
            f"{dim(rule)}")


def status(kind: str, label: str, detail: str = "") -> str:
    """A compact status line: ``  ✓ label   dim detail``."""
    symbols = {"ok": (g().check, "green"), "error": (g().cross, "red"),
               "warn": (g().warn, "yellow"), "info": (g().star, "orange"),
               "work": (g().bullet, "cyan")}
    symbol, color = symbols.get(kind, (g().dot, "gray"))
    line = f"  {paint(symbol, color)} {label}"
    if detail:
        line += f"  {dim(detail)}"
    return line


def tree(rows: Iterable[tuple[str, str]]) -> list[str]:
    """Indented ``├─ / └─`` rows with dim details."""
    items = list(rows)
    out: list[str] = []
    for index, (label, detail) in enumerate(items):
        arm = g().leaf if index == len(items) - 1 else g().branch
        out.append(f"  {dim(arm + g().h)} {label}"
                   + (f"  {dim(detail)}" if detail else ""))
    return out


def _visible_length(text: str) -> int:
    """ANSI-aware length so panels stay square when colour is on."""
    import re

    return len(re.sub(r"\x1b\[[0-9;]*m", "", text))


def panel(title: str, body: str | Iterable[str], *, width: int = 76,
          color: str = "cyan") -> str:
    """A bordered panel with a title in the top border."""
    glyph = g()
    lines = body.splitlines() if isinstance(body, str) else list(body)
    inner = max(12, width - 4)
    caption = f" {title} "
    top = (glyph.tl + glyph.h + paint(caption, color, bold=True)
           + glyph.h * max(0, inner - _visible_length(caption) - 1) + glyph.tr)
    bottom = glyph.bl + glyph.h * (inner + 1) + glyph.br
    rows = [top]
    for line in lines:
        visible = _visible_length(line)
        rows.append(glyph.v + " " + line + " " * max(0, inner - visible) + glyph.v)
    rows.append(bottom)
    return "\n".join(rows)


def banner(version: str, *, subtitle: str = "") -> str:
    """Welcome banner in the style of a modern agentic CLI."""
    from . import holidays

    glyph = g()
    lines = [
        f"  {brand()}  {paint('Welcome to NUPM', bold=True)}"
        f"  {dim(version)}",
    ]
    active = holidays.active_holiday()
    if active:
        lines.append(f"     {paint(holidays.greeting_for(active), 'orange', bold=True)}")
        if active["id"] == "christmas":
            lines.extend(f"     {dim(snow)}" for snow in holidays.SNOW_ART[:2])
    mariah = holidays.mariah_thaw()
    if mariah:
        lines.append(f"     {paint(mariah, 'orange', bold=True)}")
    if subtitle:
        lines.append(f"     {dim(subtitle)}")
    rule = dim(glyph.h * 52)
    lines.append(f"     {rule}")
    return panel("NUPM", lines, color="orange", width=64)


def tip(text: str) -> str:
    return f"  {paint(g().star, 'orange')}  {dim('Tip:')} {text}"


def prompt(text: str, *, default: bool = False) -> str:
    suffix = dim(" [Y/n]" if default else " [y/N]")
    return f"{paint('?', 'cyan', bold=True)} {text}{suffix}: "


def ask(text: str) -> str:
    """Prompt for free-form input (a number, a name, a choice).

    Unlike prompt() this adds no [y/N] decoration — that suffix belongs to
    yes/no questions only. Passing free-form text through prompt() shows
    ``[y/N]`` next to e.g. a numeric menu, which misleads users into
    typing ``y``/``n`` at a picker that expects a number.
    """
    return f"{paint('?', 'cyan', bold=True)} {text}"


class Spinner:
    """A quiet, non-blocking activity indicator with a clean finish line.

    Under a TTY it animates on stderr; otherwise it prints one static start
    line and one finish line. It never runs for --quiet/--json.
    """

    def __init__(self, label: str, *, interval: float = 0.09):
        self.label = label
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False

    def __enter__(self) -> Spinner:
        from . import ux

        if ux.flag("quiet") or ux.flag("json") or not sys.stderr.isatty() or not enabled():
            self._active = False
            return self
        self._active = True
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        return self

    def _spin(self) -> None:
        frames = g().frames
        index = 0
        while not self._stop.is_set():
            frame = paint(frames[index % len(frames)], "cyan")
            sys.stderr.write(f"\r  {frame} {self.label}")
            sys.stderr.flush()
            index += 1
            self._stop.wait(self.interval)
        sys.stderr.write("\r" + " " * (len(self.label) + 6) + "\r")
        sys.stderr.flush()

    def __exit__(self, *_exc: object) -> None:
        if not self._active:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        sys.stderr.write(status("ok", self.label) + "\n")
        sys.stderr.flush()

    def finish(self, message: str) -> None:
        """Finish early with a custom message instead of the default ✓ line."""
        if not self._active:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        sys.stderr.write(f"  {paint(g().check, 'green')} {message}\n")
        sys.stderr.flush()
        self._active = False


__all__ = ["Spinner", "banner", "brand", "code", "dim", "enabled", "g",
           "header", "paint", "panel", "prompt", "status", "tip", "tree",
           "unicode_ok"]
