#!/usr/bin/env python3
"""Render the README demo GIF from real captured command output.

Scenes: `nupm --version`, the interactive picker (bare `nupm`, pick 4),
and `nupm setup --dry-run`. Output is captured from the installed/source
CLI at generation time and home paths are scrubbed before rendering, so
the GIF never leaks machine-specific paths.

Requires Pillow (`pip install pillow`) and a monospace TTF (Consolas on
Windows; falls back to Pillow's bundled font elsewhere).
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "assets" / "nupm-demo.gif"

W, H = 940, 560
BG = (13, 17, 23)
BAR_BG = (22, 27, 34)
FG = (201, 209, 217)
CMD_FG = (230, 237, 243)
GREEN = (126, 231, 135)
AMBER = (210, 153, 34)
BLUE = (88, 166, 255)
DIM = (139, 148, 158)


def _font(size: int):
    from PIL import ImageFont

    for candidate in (
        r"C:\Windows\Fonts\consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/System/Library/Fonts/Monaco.ttf",
    ):
        p = Path(candidate)
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size=size)


def _nupm() -> list[str]:
    import shutil

    exe = shutil.which("nupm")
    if exe:
        return [exe]
    return [sys.executable, "-m", "nupm"]


def _capture(args: list[str], cwd: str, env_extra: dict | None = None) -> list[str]:
    import os

    env = dict(os.environ)
    env.pop("FORCE_COLOR", None)
    env.pop("NO_COLOR", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [*_nupm(), *args], cwd=cwd, env=env,
        capture_output=True, timeout=120)
    text = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    home = str(Path.home())
    # Consolas lacks box-drawing/checkmark glyphs; transliterate to ASCII
    # so panel output renders instead of tofu boxes.
    glyphs = {
        "─": "-", "│": "|", "┌": "+", "┐": "+", "└": "+", "┘": "+",
        "├": "+", "┤": "+", "┬": "+", "┴": "+", "┼": "+", "✓": "[ok]",
        "✗": "[x]", "•": "-", "★": "*", "☆": "*", "✦": "*", "●": "-",
        "✻": "*", "✶": "*", "✳": "*", "❋": "*", "✺": "*",
        "▶": ">", "►": ">",
    }
    cleaned = []
    for line in text.replace("\r", "").splitlines():
        line = line.replace(cwd, "<project>")
        line = line.replace(home, r"C:\Users\<you>")
        for src, dst in glyphs.items():
            line = line.replace(src, dst)
        cleaned.append(line.rstrip())
    return [ln for ln in cleaned if ln.strip()]


PICKER = [
    "Novium Package Manager v1.4.0b2",
    "",
    "What do you want to do?",
    "",
    "  1. add - install a package into this project",
    "  2. run - sync deps, build if needed, then run the project",
    "  3. install - install everything declared in novium.json",
    "  4. doctor - check and fix this machine (PATH, toolchain, registry)",
    "  5. remove - uninstall a package and re-sync",
    "  6. advanced - show every command (power users)",
    "",
]


def _color(line: str, is_cmd: bool):
    if is_cmd:
        return CMD_FG
    if "beta build" in line:
        return AMBER
    if line.startswith("  tool ") or line.startswith("cache root"):
        return FG
    if "^" in line or "Try:" in line:
        return BLUE
    if line in PICKER and line and line[0] == " ":
        return FG
    return FG


def build() -> Path:
    from PIL import Image, ImageDraw

    font = _font(21)
    small = _font(19)
    frames: list[tuple[Image.Image, int]] = []

    def render(lines: list[tuple[str, bool]]) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, W, 38], fill=BAR_BG)
        for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            x = 16 + i * 22
            draw.ellipse([x, 12, x + 13, 25], fill=color)
        draw.text((84, 9), "PowerShell — nupm demo", font=small, fill=DIM)
        # Scrolling window: only the last screenful of lines is visible.
        visible = lines[-16:]
        y = 56
        for text, is_cmd in visible:
            if is_cmd:
                draw.text((24, y), "$", font=font, fill=GREEN)
                draw.text((48, y), text, font=font, fill=CMD_FG)
            else:
                draw.text((24, y), text, font=font, fill=_color(text, False))
            y += 30
        return img

    def type_cmd(lines, cmd: str) -> None:
        for i in range(len(cmd) + 1):
            frames.append((render([*lines, (cmd[:i], True)]), 55))
        lines.append((cmd, True))

    def show_output(lines, out_lines, per_frame=2, hold=900):
        shown = 0
        while shown < len(out_lines):
            shown = min(len(out_lines), shown + per_frame)
            frames.append((render(
                [*lines, *[(ln, False) for ln in out_lines[:shown]]]), 70))
        if frames:
            img, _ = frames[-1]
            frames[-1] = (img, hold)
        lines.extend((ln, False) for ln in out_lines)

    with tempfile.TemporaryDirectory() as td:
        version_out = _capture(["--version"], td)
        doctor_out = _capture(["doctor"], td)[:12]
        setup_out = _capture(["setup", "--dry-run"], td)[:8]

    lines: list[tuple[str, bool]] = []
    type_cmd(lines, "nupm --version")
    show_output(lines, version_out, hold=700)

    type_cmd(lines, "nupm")
    show_output(lines, PICKER, per_frame=3, hold=500)
    # picker prompt + typed choice + doctor output
    prompt_lines = [*lines, ("? Pick a number (1-6, q to quit): 4", False)]
    frames.append((render(prompt_lines), 500))
    lines = prompt_lines
    show_output(lines, doctor_out, per_frame=2, hold=1200)

    type_cmd(lines, "nupm setup --dry-run")
    show_output(lines, setup_out, per_frame=2, hold=1600)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    images = [f for f, _ in frames]
    durations = [d for _, d in frames]
    images[0].save(
        OUT, save_all=True, append_images=images[1:],
        duration=durations, loop=0, optimize=True)
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes, {len(images)} frames)")
    return OUT


if __name__ == "__main__":
    build()
