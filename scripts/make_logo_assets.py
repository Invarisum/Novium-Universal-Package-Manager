#!/usr/bin/env python3
"""Regenerate the official NUPM logo assets from docs/assets/logo-nupm.svg.

Outputs (next to the SVG):
  * logo-nupm.png        1024x1024 master raster
  * logo-nupm-512.png    512x512 (avatars, README)
  * logo-nupm.gif        512x512 animated: snake slithers, tongue flicks,
                         success button pulses (used at the top of README.md)
  * logo-nupm.ico        multi-size icon for the Windows EXEs
  * social-preview.png   1280x630 GitHub social preview

Requires: pip install cairosvg pillow
"""
from __future__ import annotations

import io
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets"
SVG = ASSETS / "logo-nupm.svg"


def _render(svg_text: str, size: int) -> bytes:
    import cairosvg

    return cairosvg.svg2png(bytestring=svg_text.encode(), output_width=size, output_height=size)


def _frame(svg_text: str, index: int, frames: int = 12) -> str:
    """Inject one animation pose: snake slither, progress lag, tongue, pulse."""
    phase = 2 * math.pi * index / frames
    dx = round(15 * math.sin(phase))
    dy = round(3 * math.sin(2 * phase))
    rot = round(2.2 * math.sin(phase), 1)
    width = 370 + round(28 * math.sin(phase - 0.7))
    tongue_op = 1 if math.sin(phase + 0.9) > 0 else 0.12
    btn = 1 + 0.05 * max(0.0, math.sin(phase + 1.1))
    out = re.sub(r'(id="progFill"[^>]*?width=")\d+(")', rf"\g<1>{width}\g<2>", svg_text, count=1)
    out = out.replace(
        'id="snakeG"',
        f'id="snakeG" transform="translate({dx} {dy}) rotate({rot} 692 785)"',
        1,
    )
    out = out.replace('id="tongue"', f'id="tongue" opacity="{tongue_op}"', 1)
    out = out.replace(
        'id="btnG"',
        f'id="btnG" transform="translate(852 783) scale({btn:.3f}) translate(-852 -783)"',
        1,
    )
    return out


def _font(names: tuple[str, ...], size: int):
    from PIL import ImageFont

    for name in names:
        path = Path(name)
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


def make_social_preview(logo_png: bytes) -> Path:
    from PIL import Image, ImageDraw

    canvas = Image.new("RGB", (1280, 630), (11, 15, 20))
    logo = Image.open(io.BytesIO(logo_png)).convert("RGBA").resize((540, 540))
    canvas.paste(logo, (36, 45), logo)
    draw = ImageDraw.Draw(canvas)
    def mono(s: str) -> object:
        return _font((r"C:\Windows\Fonts\consola.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"), s)

    def bold(s: str) -> object:
        return _font((r"C:\Windows\Fonts\consolab.ttf", r"C:\Windows\Fonts\segoeuib.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"), s)

    x = 622
    draw.text((x, 88), "NOVIUM UNIVERSAL PACKAGE MANAGER", font=mono(24), fill=(45, 212, 191))
    draw.text((x, 122), "NUPM", font=bold(104), fill=(240, 246, 252))
    for i, line in enumerate([
        "Turn a fresh Windows or Linux PC",
        "into a ready-to-code, local-AI",
        "development machine — and reuse",
        "one cache across projects.",
    ]):
        draw.text((x, 262 + i * 46), line, font=mono(32), fill=(201, 209, 217))
    draw.text((x, 520), "// it works on my machine", font=mono(24), fill=(125, 133, 144))
    draw.text((x, 558), "github.com/Invarisum/Novium-Universal-Package-Manager",
              font=mono(19), fill=(129, 140, 248))
    out = ASSETS / "social-preview.png"
    canvas.save(out)
    return out


def main() -> int:
    if not SVG.is_file():
        print(f"missing {SVG}", file=sys.stderr)
        return 2
    try:
        import cairosvg  # noqa: F401
        from PIL import Image
    except ImportError:
        print("Install first: python -m pip install cairosvg pillow", file=sys.stderr)
        return 2

    svg_text = SVG.read_text(encoding="utf-8")
    png1024 = _render(svg_text, 1024)
    (ASSETS / "logo-nupm.png").write_bytes(png1024)
    png512 = _render(svg_text, 512)
    (ASSETS / "logo-nupm-512.png").write_bytes(png512)

    frames = [Image.open(io.BytesIO(_render(_frame(svg_text, i), 512))).convert("RGBA")
              for i in range(12)]
    gif_path = ASSETS / "logo-nupm.gif"
    frames[0].save(gif_path, save_all=True, append_images=frames[1:],
                   duration=130, loop=0, optimize=True)

    icon = Image.open(io.BytesIO(png512)).convert("RGBA")
    icon.save(ASSETS / "logo-nupm.ico",
              sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])

    social = make_social_preview(png1024)
    for path in [*sorted(ASSETS.glob("logo-nupm.*")), social]:
        print(f"{path.name}: {path.stat().st_size / 1024:.0f} KiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
