# Changelog

All notable changes to **strata-top** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Repository: <https://github.com/DocWeyr/strata-top>

## [1.6] - 2026-12-23

**Multi-GPU identity** — the GPU label now shows every physical card a server
uses. Peer / tensor-parallel configs (`"gpu": "2,4"`) used to fall back to
GPU0 and were mislabelled; they now render all their GPUs.

### Fixed
- `_parse_gpu_index` → `_parse_gpu_indices`: the `gpu` config field is parsed
  as a list, so `"2,4"`, `"0, 1, 2"` and JSON arrays `[2, 4]` resolve to their
  real indices (previously `int("2,4")` raised and fell back to GPU0).
- GPU identity label renders every index — the compact row and the split
  Engine box both show `[GPU2 GPU4 NVIDIA A16]` for a two-card peer.

### Changed
- `ServerCfg.gpu_index: int` → `gpu_indices: tuple[int, ...]`.
- Telemetry (util / VRAM / temp / power) reads the primary GPU
  (`gpu_indices[0]`); the identity line lists all GPUs.
- `--json` snapshot key `gpu_index` → `gpu_indices` (list).

## [1.5] - 2026-12-19

**GPU-label fix** — a small bugfix release. No feature changes; the dashboard
looks and behaves exactly as in v1.4.

### Fixed

- `_parse_gpu_index`: read the monitored GPU from the Strata config's top-level
  `gpu` field (the canonical source `server.py` derives `CUDA_VISIBLE_DEVICES`
  from) instead of only parsing a `--gpu` CLI flag with a hard-coded `0`
  fallback. Native-engine configs (e.g. NemoChonk) declare the GPU via `gpu` /
  `CUDA_VISIBLE_DEVICES` and carry no `--gpu` flag, so they were mislabelled as
  GPU0 and showed the wrong GPU's telemetry. The `--gpu` flag remains a legacy
  fallback for older configs.

## [1.4] - 2026-12-15

**Robustness & security hardening** — a maintenance release from a
code-quality and security review. No feature changes; the dashboard looks and
behaves exactly as in v1.3.

### Security

- `load_server_cfg`: warn when a Strata config's `host` is a non-loopback
  address — the API key would otherwise travel over plaintext HTTP to a remote
  host. Loopback binds (`0.0.0.0`/`::`/`*` → `127.0.0.1`) are unaffected; this
  is defence-in-depth for remote configs or SSH tunnels.

### Fixed

- `load_servers`: a single malformed entry in `strata-top.json` (missing
  `role`/`config`, a non-list `servers`, or unreadable/broken JSON) no longer
  crashes the whole monitor with a traceback — bad entries are skipped with a
  logged error and the rest still load; config-read problems now exit cleanly
  via `SystemExit`.
- `run_once` (`--once`/`--json`): replaced the fixed `sleep(1.5)` grace with a
  bounded wait for every poll thread's first `/metrics` attempt (same logic as
  `run_plain`), so a healthy but slow server (>1.5 s) is no longer falsely
  reported DOWN — fixing spurious non-zero exit codes from cron alerting.
- `load-test.py`: read the model name from the config's `model_name` key (the
  Strata configs carry `model_name`, not `model`); it previously always fell
  back to `"local"`.
- `tools/demo_traffic.sh`: exit loudly if the API key cannot be extracted from
  the config, instead of continuing with an empty bearer token.
- Module docstring version string corrected to match `__version__`.

### Changed

- Logging uses `RotatingFileHandler` (5 MB × 3 backups, ~20 MB cap) instead of
  an unbounded `FileHandler` — a persistently-down server polled at 1 Hz could
  otherwise grow `/var/log/strata-top.log` by ~260 MB/month.

## [1.3] - 2026-12-14

**Framed Dashboard** — the polished face of the v1.2 split layout. Every
metric now lives in the framed box it belongs to: the Engine box carries
identity, state, GPU telemetry and the request-quality / MoE metrics
(TTFT · drafts · hit · Experts in VRAM), while Speed, Request, Last request
and Totals keep the momentary readouts. Labels are unambiguous, the help
page mirrors the on-screen boxes section by section, and the whole dashboard
stays color-coded and readable at a glance.

### Added

- Help page (`h`): a yellow **Menu:** section on top documenting the keys —
  `q`/`Ctrl-C` quit, `r` return, `t` toggle view, `h` help.

### Changed

- **Engine box** is now the single home for request-quality and MoE metrics:
  `TTFT · drafts · hit` moved here from the *Last request* box, and
  `Experts in VRAM` (renamed from `Experts`) moved here from *Totals*.
  Priority on a short box: GPU > model > state > telemetry > TTFT/drafts/hit
  > Experts.
- **Stat box titles capitalised** — `Speed`, `Request`, `Last request`,
  `Totals` — matching the Engine box and the chart title.
- **Last request** box trimmed to `avg` + `ctx`; the `ctx` percentage now
  sits on its own row so the line fits narrow boxes.
- **Totals** box: one metric per row — `total req`, `cache`, `avg total`
  (first row relabelled from `1,586 req` to `total req 1,586`).
- **Speed** box: the `avg now` value now carries a `t/s` suffix.
- `prefill-max` label shortened to **`pref-max`** (Request box + help).
- Queued-requests field relabelled **`q` → `queued`** in the Engine box, the
  classic state row and the help page — removes the ambiguity with the `q`
  quit key.
- **Help page rebuilt around the boxes**: after the Menu section, one
  yellow-titled section per box (Chart / Engine / Speed / Request / Last
  request / Totals), so every field is easy to locate.

### Changed (2026-12-15, post-tag)

- **Speed** box: the momentary `cur/scale` readout now carries a `t/s`
  suffix as well, matching `avg now`.

### Fixed (2026-12-15, post-tag)

- `tools/capture_color.py`: render **per-cell background colours**, space
  cells included — the black-on-cyan header/footer status bars were
  invisible in the PNGs because only foreground colours were drawn. The
  JSON screen dump carries the per-cell `bg` map as well, and trailing
  blank-line trimming is bg-aware.
- `docs/screenshot-main.png` / `docs/screenshot-help.png` and the v1.3
  release assets regenerated: sustained traffic on all three servers
  (every engine `generating` at the final frame), continuous braille
  charts, visible status bars, current `t/s` readouts.

## [1.2] - 2026-12-14

**A test of the new data visualization format.** Built and validated in the
strata-viz test project, the split/framed layout is introduced into strata-top
with this release: a chart box beside an Engine box on top, four stat boxes
below, and a `t` key to toggle back to the classic text view.

### Added

- **Split (framed) layout** — new default at terminal width ≥ 80 columns:
  the tok/s braille chart is narrowed to half the panel and placed in a box
  titled `┌─ Port:<port> · <ROLE> ─┐` (title in the top border, Strata-Monitor
  style). The classic full-width layout from v1.1 remains available as a
  fallback below 80 columns or when the chart is disabled.
- **Engine box** beside the chart: model name + GPU index (yellow), state ·
  queue · uptime and per-GPU telemetry (util · VRAM · temp · power; red at
  ≥ 85 °C / stale). On a short box the content priority is GPU > model >
  state > telemetry, with the GPU line shown above the model name.
- **Four momentary stat boxes** below the chart: **speed** (tok/s bar vs.
  session peak spanning the full box width, plus current/peak and avg-now),
  **request** (prefill · prefill-max · gen · elapsed), **last request**
  (TTFT · drafts · hit · avg last · ctx) and **totals** (req · cache ·
  avg total · Experts). Box widths derive from a single source of truth
  (`_stat_widths`) so the chart box aligns vertically with the row beneath.
- **`t` key** — toggles between the framed (table) and the classic (text)
  layout; shown as `t:table/text` in the footer menu and on the help page.
- **Status bars** — the top two rows (row 0: clock · uptime; row 1:
  interval · processes · RAM · CPU) and the bottom menu bar render as
  full-width black-on-cyan highlights with the top rows centred; an
  `A_REVERSE` fallback applies when colours are unavailable.
- New rendering helpers: `_split_header`, `_engine_box_rows`, `_stat_boxes`,
  `_stat_widths` and `_center_bar`.

### Changed

- Top header reorganised: clock + uptime on row 0; interval · processes ·
  RAM · CPU on row 1.
- Footer menu: `t:table/text` precedes `h:help`.

## [1.1] - 2026-12-14

### Changed

- Last-request row reordered to `TTFT … · drafts … · hit … · avg last: … t/s · ctx …`
  (was `avg last: … · TTFT … · drafts … · hit … · ctx …`).
- `avg last` and `ctx` on the last-request row now render green, and
  `avg total` on the totals row renders yellow — a panel row's color key
  may be a list of `(text, color)` segments painted left to right; the
  rest of each row stays dim. Help page (`h`) updated to match.
- Idle state is now visually consistent across the panel: the `state=…`
  row and the `tok/s` speedometer row render **cyan** when the engine is
  idle (previously dim/white), matching the cyan idle chart. Busy rows
  stay green; only the idle case changed.

### Fixed

- Documentation screenshots: braille chart glyphs (U+2800–U+28FF) rendered
  as `.notdef` boxes because DejaVu Sans Mono has no braille coverage.
  `docs/screenshot-main.png` and `docs/screenshot-help.png` are regenerated
  with real terminal colors (green busy / cyan idle / yellow accents) and
  real braille glyphs (FreeMono fallback for the braille range, identical
  9 px cell width).

## [1.0] - 2026-12-10

### Added

- Host telemetry line (top of the TUI, also in `--once` / `--plain`):
  system RAM and CPU load from `/proc/meminfo` + `/proc/stat` —
  `RAM 216.0/251.6 GiB · CPU 2.5%` (stdlib only, no psutil).
- `ctx` context-window fill at the end of the last-request row:
  `ctx 10,857/300,000 (4%)` — the active request's prompt + generated
  tokens, else the last request's prompt + output tokens, against
  `engine.max_context` (same semantics as the Strata monitor's Overview).
- `Experts in VRAM` MoE expert-cache segment at the end of the totals row:
  `Experts in VRAM 8,383/10,240 (82%)` from `engine.expert_slots` /
  `engine.experts`; omitted when the engine reports no expert fields.
- `load-test.py` — concurrent load-test tool for the monitored Strata
  servers (stdlib only; fires N parallel chat completions per server at
  the same time, reports per-server tok/s and errors).

### Changed

- Engine uptime (`up …`) moved from the totals row to the state row —
  last field, after the power draw.
- Consistent ` ·  ` separators on the identity, state and port rows.
- Header row: the `strata-top uptime` label replaces the bare `uptime`.

## [0.9] - 2026-12-09

### Fixed

- TUI mode no longer corrupts the screen when `/var/log/strata-top.log` is
  not writable (e.g. a non-root user): with an empty handler list,
  `logging.lastResort` printed WARNING+ records to stderr on every poll
  cycle. A `NullHandler` now silences file logging in that case;
  `STRATA_TOP_LOG` remains the escape hatch for a writable log target.

### Changed

- Repository URLs unified to the canonical `DocWeyr/strata-top` casing
  (README, CHANGELOG); README configuration paragraph re-wrapped.

## [0.8] - 2026-12-09

**First GitHub Release** — v0.8 is published on GitHub as the project's first
public release: <https://github.com/DocWeyr/strata-top/releases/tag/v0.8> (tag `v0.8`).

### Added

- `--version` flag; the version string is centralized in `__version__`.
- `--once` / `--json` exit with code **1** when at least one server is DOWN —
  a ready-made hook for cron monitoring/alerting.
- Session-peak tok/s (`tok_max`): the speedometer bar reference now survives
  the chart window scrolling and idle periods instead of collapsing to `0.0/0.0`.
- GPU telemetry staleness marker: rows older than 10 s are shown as `(stale Ns)`;
  `--json` includes `gpu.age_s`.
- Server `host` is read from each Strata config (`0.0.0.0`/`::` → `127.0.0.1`),
  so non-loopback binds and remote monitoring work.
- "Terminal too small" notice (below 40x10) instead of an illegible UI.

### Changed

- `panel_lines()` decomposed into per-row helpers (`_row_identity`, `_row_state`,
  `_chart_rows`, `_row_throughput`, `_row_progress`, `_row_last`, `_row_totals`).
- TUI key responsiveness: `getch` wakes every ≤200 ms regardless of `--interval`;
  redraws follow the poll deadline; immediate redraw on `h`/`r`/resize.
- Poll loops use drift-corrected waits (`interval − elapsed`), so a slow
  `/metrics` fetch no longer stacks requests on the server.
- `--plain` prints real data (or `DOWN`) on its first pass — no more
  `waiting…` / `gpu=n/a` flicker at startup.
- Chart time axis labels the full displayed window when history is shorter
  than the window (zero-padded left edge).
- All documentation and code comments are now in English.
- Requirements stated consistently as Python 3.9+ (3.11+ recommended).

### Fixed

- `nvidia-smi` parsing: a single `N/A` field (e.g. `power.draw` on cards
  without a power sensor) no longer discards the whole GPU row.
- `--interval` / `--probe` values ≤ 0 are rejected at startup (previously
  could busy-loop the poll threads).
- `samples(limit<=0)` returned the whole ring buffer (`[-0:]` slice bug).
- Collector state is keyed by server index — duplicate entries pointing at
  the same host:port no longer share snapshots/history.
- `locale.setlocale("C.UTF-8")` no longer crashes on systems without that locale.
- `tools/demo_traffic.sh`: the API key is no longer passed via curl argv
  (visible in `ps`); it goes through a temporary 0600 curl config file (`-K`),
  removed on exit.
- `install.sh`: `/var/log/strata-top.log` is now mode 0640.

## [0.7] - 2026-12-09

Development pre-release — not published on GitHub.

- Braille tok/s charts with per-panel time axes, compact panels, `h` help page,
  `r` back key, uptime in the header.
- Config-driven server list (any number of servers); API keys are read from
  each Strata config JSON at startup and never logged.
- Symlink-safe default config resolution (`realpath`); install directory
  renamed to `/opt/strata-top`; MIT license and authorship notices added.
- tok/s bar scale equals the achieved window max (no floor).
