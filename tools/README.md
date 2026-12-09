# tools/ — screenshot toolchain

Scripts used to produce the screenshots in the main README. Nothing here is
needed to run strata-top itself.

| Script | Depends on | Purpose |
|---|---|---|
| `capture_tui.py` | Python 3 + `pyte` (0.8.2) | runs the TUI in a PTY at a fixed size, emulates the terminal, dumps the screen as plain text |
| `render_tui_png.py` | Python 3 + Pillow | renders a captured text screen to PNG (GitHub-dark theme, DejaVu Sans Mono) |
| `demo_traffic.sh` | bash + curl + python3 | **demo traffic generator** — sends short chat requests (~85 s, every 7 s per server) to the monitored servers so the 1 Hz history charts show live generations |

## Regenerating the screenshots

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
- If `from PIL import _imaging` fails with an ImportError, your `PYTHONPATH`
  probably points at another virtualenv's site-packages; run the renderer with
  `env -u PYTHONPATH python3 tools/render_tui_png.py ...`.
