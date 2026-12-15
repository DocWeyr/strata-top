#!/usr/bin/env python3
"""Capture the strata-top TUI in a PTY (pyte) and render it as a color PNG.

Usage: capture_color.py <out.png> [run_seconds] [cols] [rows] [mode]
  mode: main (default; runs with --probe 5) | help (sends 'h' after 10 s)

Also writes <out>.json — a raw screen dump (text + per-character foreground
AND background colour names) so the PNG can be re-rendered with different
fonts or settings without re-capturing the live TUI. Backgrounds matter: the
header/footer status bars are black-on-cyan fields padded with spaces.

Dependencies: pyte + Pillow, e.g.
  python3 -m venv /opt/strata-top/tools/.venv
  /opt/strata-top/tools/.venv/bin/pip install pyte==0.8.2 pillow
  /opt/strata-top/tools/.venv/bin/python tools/capture_color.py out.png 220

Fonts: text uses DejaVu Sans Mono; braille chart glyphs (U+2800-U+28FF)
fall back to FreeMono — DejaVu Sans Mono has no braille coverage and
would render .notdef boxes instead of the charts.

For docs screenshots under load, generate traffic first (see
demo_traffic.sh), then capture with run_seconds >= the chart window
(~220 s fills the full 205 s axis).
"""
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

import pyte
from PIL import Image, ImageDraw, ImageFont

APP = os.environ.get("STRATA_TOP_BIN", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "strata-top.py"))
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
# DejaVu Sans Mono has NO braille glyphs (U+2800-U+28FF render as .notdef
# boxes). FreeMono is metrically identical for the cell width (9.0 px at
# size 15) and has real braille — used ONLY for braille-range chars.
BRAILLE_FONT_PATH = "/usr/share/fonts/truetype/freefont/FreeMono.ttf"
BRAILLE_DY = 2  # nudge braille dots down to sit with the latin text mass
BG = (13, 17, 23)
FG_DEFAULT = (230, 237, 243)

# pyte 0.8.2 reports Grapheme.fg as a color NAME (string), not an SGR code.
# 'brown' is pyte's name for yellow (SGR 33); the TUI's "dim" pair is
# COLOR_WHITE -> 'white'.
ANSI = {
    "black": (0, 0, 0), "red": (205, 49, 49), "green": (35, 178, 92),
    "brown": (215, 186, 66), "yellow": (215, 186, 66), "blue": (66, 136, 255),
    "magenta": (188, 88, 205), "cyan": (38, 200, 205), "white": (200, 200, 200),
}


def capture(cols: int, rows: int, total_s: float, help_after: float | None = None):
    screen = pyte.Screen(cols, rows)
    stream = pyte.Stream(screen)
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    pid = os.fork()
    if pid == 0:
        os.close(master)
        os.setsid()
        try:
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        except OSError:
            pass
        if slave > 2:
            os.dup2(slave, 0)
            os.dup2(slave, 1)
            os.dup2(slave, 2)
            os.close(slave)
        os.environ["TERM"] = "xterm-256color"
        os.environ["LANG"] = "C.UTF-8"
        if help_after is None:
            os.execvp(APP, [APP, "--probe", "5"])
        else:
            os.execvp(APP, [APP])
        os._exit(127)
    os.close(slave)
    start = time.time()
    help_sent = help_after is None
    while time.time() - start < total_s:
        elapsed = time.time() - start
        if not help_sent and elapsed >= help_after:
            os.write(master, b"h")
            help_sent = True
        r, _, _ = select.select([master], [], [], 0.2)
        if master in r:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            stream.feed(data.decode("utf-8", errors="replace"))
    # drain a bit
    end = time.time() + 1.5
    while time.time() < end:
        r, _, _ = select.select([master], [], [], 0.2)
        if master in r:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            stream.feed(data.decode("utf-8", errors="replace"))
    os.kill(pid, signal.SIGINT)
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            wp, _ = os.waitpid(pid, os.WNOHANG)
            if wp:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    os.close(master)
    return screen


def render(screen: pyte.Screen, png_path: str, font_size: int = 15) -> None:
    font = ImageFont.truetype(FONT, font_size)
    braille_font = ImageFont.truetype(BRAILLE_FONT_PATH, font_size)
    pad = 16
    line_h = int(font_size * 1.4)
    rows_txt = ["".join(ch.data for ch in screen.buffer[y].values())
                for y in range(len(screen.buffer))]

    def _has_bg(y: int) -> bool:
        return any(ch.bg != "default" for ch in screen.buffer[y].values())

    # Drop trailing blank lines — but keep lines that carry a background
    # colour: status bars are padded with spaces across the full width, so
    # .strip() alone would eat them.
    while (rows_txt and not rows_txt[-1].strip()
           and not _has_bg(len(rows_txt) - 1)):
        rows_txt.pop()
    cw = font.getlength("M")
    w = int(cw * max((len(ln) for ln in rows_txt), default=1)) + 2 * pad
    h = line_h * len(rows_txt) + 2 * pad
    img = Image.new("RGB", (max(w, 400), h), BG)
    d = ImageDraw.Draw(img)
    for y in range(len(rows_txt)):
        for x, ch in enumerate(screen.buffer[y].values()):
            # Background FIRST, for every cell — including spaces. The
            # header/footer status bars are black text on a cyan field
            # padded to the full row width; ignoring ch.bg (or skipping
            # space cells) makes the bars vanish into the dark page.
            bg = ANSI.get(ch.bg, BG)
            if bg != BG:
                d.rectangle((pad + x * cw, pad + y * line_h,
                             pad + (x + 1) * cw - 1, pad + (y + 1) * line_h - 1),
                            fill=bg)
            data = ch.data
            if data == " ":
                continue
            fg = ANSI.get(ch.fg, FG_DEFAULT)
            if 0x2800 <= ord(data) <= 0x28FF:
                d.text((pad + x * cw, pad + y * line_h + BRAILLE_DY), data,
                       font=braille_font, fill=fg)
            else:
                d.text((pad + x * cw, pad + y * line_h), data,
                       font=font, fill=fg)
    img.save(png_path)
    print(f"{png_path}: {img.size[0]}x{img.size[1]}px, {len(rows_txt)} lines")


if __name__ == "__main__":
    out = sys.argv[1]
    run_s = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    cols = int(sys.argv[3]) if len(sys.argv) > 3 else 110
    rows = int(sys.argv[4]) if len(sys.argv) > 4 else 45
    mode = sys.argv[5] if len(sys.argv) > 5 else "main"
    scr = capture(cols, rows, run_s, help_after=10 if mode == "help" else None)
    render(scr, out)
    # Raw screen dump (text + per-char fg names) so the PNG can be re-rendered
    # with different fonts/settings WITHOUT re-capturing the live TUI.
    import json
    dump = {"cols": cols, "rows": len(scr.buffer), "lines": []}
    for y in range(len(scr.buffer)):
        chars = scr.buffer[y]
        dump["lines"].append({
            "text": "".join(c.data for c in chars.values()).rstrip(),
            "fg": {str(x): c.fg for x, c in chars.items() if c.data.strip()},
            # bg map covers spaces too — status bars live in the background
            "bg": {str(x): c.bg for x, c in chars.items()
                   if c.bg != "default"},
        })
    json_path = out.rsplit(".", 1)[0] + ".json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(dump, f, ensure_ascii=False)
    print(f"screen dump: {json_path}")
