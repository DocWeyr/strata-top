# strata-top

**nvtop-style real-time terminal monitor for Strata inference servers.**

`strata-top` polls `GET /metrics` on your Strata servers (default 1 Hz) and renders a
curses TUI with one panel per server: live generation speed (tok/s), a smooth braille
history chart, per-GPU telemetry, last-request stats and lifetime totals. Press `h`
in-app for a full field reference.

strata-top is an **independent companion tool** for the
[Strata inference server](https://github.com/Niko1221/Strata) — not affiliated
with the Strata project.

- **Zero third-party dependencies** — pure Python standard library (`curses` + `urllib`)
  plus the `nvidia-smi` binary for GPU stats. No `pip install`, no venv, no network
  access beyond polling your own Strata servers.
- **Single source of truth for secrets** — API keys, ports, model names and GPU indices
  are read at startup from each server's own Strata config JSON. Keys are never stored
  in strata-top, never logged, never passed on the command line.
- **Any number of servers** — the monitored list lives in an editable JSON file
  (`strata-top.json`); 1, 3, 6, 10 servers all work. Nothing is hard-coded.

Version: **v1.3**

Author: **DocWeyr** · Copyright (c) 2026 DocWeyr (2026-12-10) · License: **MIT** — see `LICENSE`.
Companion tool for [Strata](https://github.com/Niko1221/Strata) — independent, not affiliated.
Repository: [github.com/DocWeyr/strata-top](https://github.com/DocWeyr/strata-top) · Releases: [CHANGELOG.md](CHANGELOG.md)

---

## Requirements

| Component | Required? | Notes |
|---|---|---|
| Python **3.9+** (3.11+ recommended) | yes | standard library only. Tested on 3.13.5. The code uses `from __future__ import annotations` and has no 3.10+/3.11+-only syntax. |
| `curses` module | yes | part of the Python stdlib on Linux (`/usr/lib/python3.x/curses`). Present in normal `python3` installs. |
| `nvidia-smi` | optional | only for GPU telemetry (util %, VRAM, °C, W). If missing, panels show `(nvidia-smi unavailable)` but tok/s, hit, cache, drafts etc. still work. Ships with the NVIDIA driver. |
| Strata config JSONs | yes | the files referenced by `strata-top.json` must exist and be readable (they supply port / api_key / model / --gpu). |
| Network to `/metrics` | yes | localhost or LAN reachability to each Strata server's port. |

**No package installation is required** on a typical Debian/Ubuntu/RHEL host that already
has `python3` — everything strata-top imports is in the standard library.

---

## Quick start

### Option A — installer (recommended)

```bash
# clone the repository (or copy the directory) to the target machine, then:
git clone https://github.com/DocWeyr/strata-top.git
cd strata-top
sudo ./install.sh            # installs to /opt/strata-top + /usr/local/bin/strata-top
sudo nano /opt/strata-top/strata-top.json   # point 'config' at your Strata configs
strata-top                   # run the TUI
```

### Option B — manual

```bash
sudo mkdir -p /opt/strata-top
sudo install -m 0755 strata-top.py   /opt/strata-top/strata-top.py
sudo install -m 0644 strata-top.json.sample /opt/strata-top/strata-top.json
sudo ln -sf /opt/strata-top/strata-top.py /usr/local/bin/strata-top
strata-top
```

---

## Configuration — `strata-top.json`

The server list lives in `strata-top.json` (next to the **real** script by default —
the path is resolved with `realpath`, so running strata-top through a symlink, e.g.
`/root/strata-top.py -> /opt/strata-top/strata-top.py`, still finds the config).
The repository ships a template — **`strata-top.json.sample`** — copy it to
`strata-top.json` and edit it; the real file is git-ignored, so your local
paths never reach a commit. It is plain JSON; strata-top reads only the
`servers` array — keys starting with `//` or `_` are ignored, so you can
embed notes in the file.

```jsonc
{
  "servers": [
    { "role": "MAIN", "config": "/path/to/your/strata-config.json" }
  ]
}
```

- **`role`** — short panel label (keep unique).
- **`config`** — absolute path to that server's **own Strata config JSON**. strata-top
  reads `port`, `api_key`, `model_name` and the `--gpu` flag from it.

> **Security — remote monitoring.** strata-top authenticates with
> `Authorization: Bearer <api_key>` over **plain HTTP**. On `localhost` that is fine,
> but across an untrusted network the key can be intercepted. To monitor a **remote**
> server, use a **VPN, an SSH tunnel, or another secured channel** — never send the
> API key over the open internet.

**Add a server:** copy an object in `servers`, give it a unique `role`, point `config` at
the new server's Strata JSON. **Remove:** delete the object. Then **restart strata-top**
(the list is read once at startup).

Override the file location per-run with `--config FILE` (same schema).

---

## Usage

```
strata-top.py                  TUI (default)
strata-top.py --once           single plain-text snapshot (scripts/cron)
strata-top.py --json           single JSON dump
strata-top.py --plain          looping one-line-per-server output (logs)
strata-top.py --probe 5        TUI + synthetic probe request every 5 s
strata-top.py --interval 2     poll interval in seconds (default 1.0)
strata-top.py --chart-h ROWS   area-chart height (default: auto-fit)
strata-top.py --config FILE    server-list override
strata-top.py --version        print version and exit
```

`--once` / `--json` exit with code **1** when at least one server is DOWN —
usable directly from cron for alerting (0 = all servers answered).

`--probe N` keeps the speedometer moving while idle by sending a tiny chat
completion every N seconds; probe requests land in the servers' conversation
cache / request history (same caveat as `tools/demo_traffic.sh`).

Any symlink to `strata-top.py` works from any directory — the default config path
follows the **real** file, not the link:

```bash
ln -s /opt/strata-top/strata-top.py ~/strata-top.py
~/strata-top.py            # finds /opt/strata-top/strata-top.json
```

### TUI keys

| Key | Action |
|---|---|
| `h` | open the help page (field reference) |
| `r` | return from help to the generation view |
| `t` | toggle classic text / Framed Dashboard view |
| `q` / `Ctrl-C` | quit |

### Panel layout (per server)

At terminal width ≥ 80 columns strata-top renders the **Framed Dashboard**
(see the screenshots below): each server gets a braille **tok/s chart** in a
box titled `Port:<port> · <role>`, beside an **Engine** box, with four stat
boxes underneath — **Speed · Request · Last request · Totals**. Narrow
terminals, or the `t` key, fall back to the classic full-width text layout.

What each box shows:

- **Engine** — GPU + model (yellow); `state · queued · up`; GPU telemetry
  (`util · VRAM · °C · W`); `TTFT · drafts · hit`; `Experts in VRAM` (MoE
  expert-cache slots, hidden for dense models).
- **Speed** — tok/s bar against the session peak, the momentary
  `cur/scale t/s` readout and `avg now` (mean decode speed of the current
  request).
- **Request** — in-flight progress: `prefill`, `pref-max`, `gen · elapsed`.
- **Last request** — most recent completed request: `avg` (its mean decode
  speed) and `ctx` (context-window fill).
- **Totals** — lifetime: `total req`, `cache`, `avg total` (token-weighted
  mean decode speed: total output tokens ÷ total decode time since engine
  start).

Press `h` in the TUI for the full English description of every field.

---

## Screenshots

Main view — three servers under sustained demo traffic (every engine
`generating` at the capture instant, continuous history charts):

![strata-top main view](docs/screenshot-main.png)

Help page (`h` in the TUI):

![strata-top help page](docs/screenshot-help.png)

The screenshot toolchain lives in [`tools/`](tools/): PTY capture via `pyte`,
color PNG render via Pillow (real terminal colors — including the
black-on-cyan status bars — and braille glyphs via a FreeMono fallback),
and a demo-traffic generator (synthetic probes alone are too brief for the
1 Hz charts).

---

## Architecture

```
strata-top.json ──load_servers()──> [ServerCfg(role, port, api_key, model, gpu_index), ...]
                                          │
        each Strata config JSON ──────────┘  (port/api_key/model/--gpu read here)

MetricsCollector thread ──1 Hz──> GET http://127.0.0.1:<port>/metrics ──> Snapshot
GpuMonitor thread ─────────────> nvidia-smi (per gpu_index) ────────────> GpuStat
Prober thread (optional) ──────> synthetic /v1/chat/completions probe

main thread: curses loop -> draw() -> panel_lines() per server
```

- **`load_servers()`** reads `strata-top.json` (or `--config`), then `load_server_cfg()`
  pulls port/key/model/gpu from each Strata config. Bad entries are skipped with a log
  line; if none load, strata-top exits with a clear message.
- **`MetricsCollector`** polls `/metrics` in a background thread, keeps a 600-sample
  ring buffer per server (10 min at 1 Hz) and tracks the session `pref-max`.
- **`GpuMonitor`** shells out to `nvidia-smi` per GPU index. Note: the `hardware` block
  in `/metrics` is **not** trusted on some servers (it can report the wrong card), so GPU
  stats come from `nvidia-smi` directly.
- **Rendering** is incremental (curses `erase()` + diff). Charts use braille (UTF-8) with
  a block-character fallback when the terminal is not UTF-8.
- Errors are logged to `/var/log/strata-top.log`; nothing secret is ever logged.

---

## Migrating to another server

strata-top is **two files + a JSON list**. There is nothing to compile and no packages
to install on a normal Linux host with `python3`.

### What you need on the target

1. `python3` ≥ 3.9 with the `curses` module (standard on Linux; verify with
   `python3 -c "import curses"`).
2. *(optional)* `nvidia-smi` for GPU telemetry — present wherever the NVIDIA driver is.
3. The Strata server config JSONs that `strata-top.json` will reference (these already
   exist on any machine running Strata).
4. Network reachability to each Strata server's `/metrics` port.

### Steps

```bash
# 1. Copy the directory to the target (scp/rsync/usb — whatever you use)
rsync -a /opt/strata-top/ target:/opt/strata-top-src/

# 2. Run the installer on the target
ssh target
cd /opt/strata-top-src
sudo ./install.sh                 # -> /opt/strata-top + /usr/local/bin/strata-top

# 3. Point the server list at THIS machine's Strata configs
sudo nano /opt/strata-top/strata-top.json

# 4. Run
strata-top
```

The installer is idempotent and **never overwrites an existing `strata-top.json`** at the
destination (it keeps your edits); it only creates one if missing.

### Fully manual (no installer)

```bash
mkdir -p ~/strata-top
cp strata-top.py ~/strata-top/
cp strata-top.json.sample ~/strata-top/strata-top.json
python3 ~/strata-top/strata-top.py
```

Because strata-top resolves its default config relative to the **real** script location
(symlinks are resolved with `realpath`), any symlink to `strata-top.py` works from
anywhere; alternatively just run it with `--config /path/to/strata-top.json`.

---

## Installer (`install.sh`)

`install.sh` checks prerequisites and installs the app. It is safe to re-run.

What it does:
1. Verifies `python3` ≥ 3.9 (warns below 3.11) and the `curses` module.
2. Checks for `nvidia-smi` (warns — not fatal — if absent).
3. Installs `strata-top.py` (mode 0755) and creates `strata-top.json` (mode 0644)
   from `strata-top.json.sample` under `/opt/strata-top` (override with `INSTALL_DIR=...`).
4. Creates/refreshes the symlink `/usr/local/bin/strata-top` (override with `BIN_LINK=...`).
5. Ensures `/var/log/strata-top.log` is writable.
6. Prints next steps.

It does **not** install any packages (none are needed) and does **not** touch your
existing `strata-top.json` if one is already present.

```bash
sudo INSTALL_DIR=/opt/strata-top BIN_LINK=/usr/local/bin/strata-top ./install.sh
```

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `TUI unavailable (...). Non-interactive shell?` | No real terminal (cron/ssh without tty). Use `--once`, `--json` or `--plain`. |
| `server config not found: .../strata-top.json` | Copy `strata-top.json.sample` to `strata-top.json` and edit it (or pass `--config FILE`). Running via a symlink? Builds before 2026-12-09 looked for the config next to the *link* (`abspath`) — fixed with `realpath`; copy the current `strata-top.py` or use `--config /opt/strata-top/strata-top.json`. |
| `no server configs loaded` | Every entry in `strata-top.json` failed to load — check the paths and the `skipping ...` log lines in `/var/log/strata-top.log`. |
| Panel shows `DOWN` | The Strata server isn't answering `/metrics` on that port — check the service and firewall. |
| `(nvidia-smi unavailable)` | `nvidia-smi` not installed / not on PATH. GPU stats are disabled; everything else works. |
| GPU row shows `(stale Ns)` | `nvidia-smi` is failing transiently — last known telemetry is shown with its age; check the driver and `/var/log/strata-top.log`. |
| Can't write `/var/log/strata-top.log` | Run as root, or redirect the log: `STRATA_TOP_LOG=/path/you/can/write strata-top`. |
| Chart shows blocks instead of smooth line | Terminal is not UTF-8. Set `LANG=en_US.UTF-8` (or any `*UTF-8*`). |
| Stale data after editing a Strata config | strata-top reads configs at startup — restart it. |

---

## Files

| Path | Purpose |
|---|---|
| `/opt/strata-top/strata-top.py` | the application (single file, stdlib only) |
| `/opt/strata-top/strata-top.json` | server list (editable; any number of servers) — created from `strata-top.json.sample` by the installer |
| `/opt/strata-top/install.sh` | prerequisite-checked installer |
| `/opt/strata-top/README.md` | this document |
| `/opt/strata-top/CHANGELOG.md` | release history (v0.8 = first GitHub Release) |
| `/opt/strata-top/LICENSE` | MIT license text (Copyright (c) 2026 DocWeyr) |
| `/opt/strata-top/tools/` | screenshot toolchain (capture / render / demo traffic generator) |
| `/var/log/strata-top.log` | error log (never contains API keys) |

---

## Changelog

The full release history lives in [CHANGELOG.md](CHANGELOG.md) —
v0.8 (2026-12-09) is the first GitHub Release.

---

*strata-top v1.3 — zero-dependency Strata monitor. Copyright (c) 2026 DocWeyr · MIT License.*