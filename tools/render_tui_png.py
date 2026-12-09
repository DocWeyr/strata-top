#!/usr/bin/env python3
"""Render a captured TUI text file to a PNG (GitHub-dark theme, DejaVu Sans Mono).

Usage: render_tui_png.py <in.txt> <out.png> [font_size]
"""
import sys

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BG = (13, 17, 23)    # GitHub dark background
FG = (230, 237, 243)  # GitHub dark foreground
PAD = 16


def render(txt_path: str, png_path: str, font_size: int = 15) -> None:
    with open(txt_path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()

    font = ImageFont.truetype(FONT, font_size)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    max_w = max(probe.textbbox((0, 0), ln, font=font)[2] for ln in lines)
    line_h = int(font_size * 1.4)
    w = max_w + 2 * PAD
    h = line_h * len(lines) + 2 * PAD

    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    for i, ln in enumerate(lines):
        d.text((PAD, PAD + i * line_h), ln, font=font, fill=FG)
    img.save(png_path)
    print(f"{png_path}: {w}x{h}px, {len(lines)} lines")


if __name__ == "__main__":
    render(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 15)
