# tools/ — screenshot toolchain

Scripts used to produce the screenshots in the main README. Nothing here is
needed to run strata-top itself.

| Script | Depends on | Purpose |
|---|---|---|
| `capture_tui.py` | Python 3 + `pyte` (0.8.2) | runs the TUI in a PTY at a fixed size, emulates the terminal, dumps the screen as plain text |
| `render_tui_png.py` | Python 3 + Pillow | renders a captured text screen to PNG (GitHub-dark theme, DejaVu Sans Mono) |
| `capture_color.py` | Python 3 + `pyte` (0.8.2) + Pillow | runs the TUI in a PTY and renders a **color** PNG — real terminal colors (green busy / cyan idle / yellow accents, per-cell **backgrounds** incl. the black-on-cyan status bars) and real braille chart glyphs (FreeMono fallback; DejaVu Sans Mono has no U+2800–U+28FF coverage). Also writes a JSON screen dump (`<out>.json`: text + per-char fg AND bg color names) so the PNG can be re-rendered without re-capturing. This is what the v1.3 `docs/screenshot-*.png` were generated with. |
| `demo_traffic.sh` | bash + curl + python3 | **demo traffic generator** — sends short chat requests (~85 s, every 7 s per server) to the monitored servers so the 1 Hz history charts show live generations |

## Color screenshots (`capture_color.py`)

The v1.3 docs screenshots are color renders. Recreate them with the
persistent venv (git-ignored, lives at `tools/.venv`):

```bash
# one-off setup (already done on this machine):
python3 -m venv /opt/strata-top/tools/.venv
/opt/strata-top/tools/.venv/bin/pip install pyte==0.8.2 pillow

# demo traffic in the background, then capture the main view:
STRATA_KEY_CONFIG=/path/to/strata-config.json bash tools/demo_traffic.sh &
/opt/strata-top/tools/.venv/bin/python tools/capture_color.py /tmp/main-color.png 220

# help page (sends 'h' after 10 s):
/opt/strata-top/tools/.venv/bin/python tools/capture_color.py /tmp/help-color.png 14 110 45 help
```

The renderer paints every cell's **background first** (the status bars are
black-on-cyan fields padded with spaces — skipping bg cells, or bg-only
lines, makes them vanish), then the glyph. Each run also writes
`<out>.json` — the raw screen (text + per-character foreground AND
background color names) — so the PNG can be re-rendered with different
fonts or sizes without re-capturing the live TUI.

## Regenerating the screenshots (legacy monochrome pipeline)

Pre-v1.1 text-only pipeline, kept for reference — the current docs
screenshots are color renders via `capture_color.py` (section above).

```bash
# 1. one-off venv with the terminal emulator (capture only)
python3 -m venv /tmp/shot-venv && /tmp/shot-venv/bin/pip install pyte==0.8.2

# 2. demo traffic in the background, then capture the main view (~85 s window)
bash tools/demo_traffic.sh &
/tmp/shot-venv/bin/python tools/capture_tui.py main /tmp/main.txt 80
wait

# 3. capture the help page (sends 'h' after 10 s)
/tmp/shot-venv/bin/python tools/capture_tui.py help /tmp/help.txt

# 4. render to PNG
python3 tools/render_tui_png.py /tmp/main.txt docs/screenshot-main.png
python3 tools/render_tui_png.py /tmp/help.txt docs/screenshot-help.png
```

Notes:

- `capture_tui.py` finds the TUI next to the repo root
  (override with `STRATA_TOP_BIN=/path/to/strata-top.py`).
- `demo_traffic.sh` (the demo traffic generator) reads the API key from a
  Strata config JSON at runtime (**required:** set
  `STRATA_KEY_CONFIG=/path/to/strata-config.json`); the key is never stored in
  this repo and never passed via curl argv — it goes into a temporary 0600
  curl config file (`-K`), removed on exit.
- Synthetic probes alone (`--probe 5`) are too brief for the 1 Hz charts —
  that is why `demo_traffic.sh` exists.
- Short demo bursts (~120 tokens) still leave visible gaps in the charts;
  for dense screenshot charts fire longer generations (high `max_tokens`)
  continuously — the final capture frame lands at `run_seconds + 0…6 s`,
  so the traffic must cover the whole window (chart ≈ last 92 s at 110
  columns framed, ≈ 206 s classic).
- If `from PIL import _imaging` fails with an ImportError, your `PYTHONPATH`
  probably points at another virtualenv's site-packages; run the renderer with
  `env -u PYTHONPATH python3 tools/render_tui_png.py ...`.
