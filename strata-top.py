#!/usr/bin/env python3
"""strata-top — nvtop-style real-time monitor for Strata inference servers.

Polls GET /metrics on configured Strata servers (default 1 Hz) and renders a
curses TUI with one panel per server: live tok/s, sparkline timeline,
last-request stats, per-GPU telemetry (nvidia-smi) and lifetime totals.

Zero third-party dependencies (curses + urllib + nvidia-smi). Python 3.9+
(3.11+ recommended).

Usage:
  strata-top.py                  TUI (quit: q/Ctrl-C · help: h · back: r)
  strata-top.py --version        print version and exit
  strata-top.py --once           single plain-text snapshot (scripts/cron)
  strata-top.py --json           single JSON dump
  strata-top.py --plain          looping one-line-per-server output (logs)
  strata-top.py --probe 5        TUI + synthetic probe request every 5 s
  strata-top.py --interval 2     poll interval in seconds (default 1.0)
  strata-top.py --config FILE    override the server list (default: strata-top.json
                                 beside the script - edit it to add/remove servers)

API keys are read at startup from the Strata config JSONs (single source of
truth) and are never logged nor passed on the command line.

Version 1.0 · Author: DocWeyr · 2026-12-10
Copyright (c) 2026 DocWeyr — MIT License (see the LICENSE file).
Companion tool for the Strata inference server (https://github.com/Niko1221/Strata);
independent project, not affiliated with Strata.
"""
from __future__ import annotations

import argparse
import curses
import json
import locale
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

__version__ = "1.1"

LOG_PATH = os.environ.get("STRATA_TOP_LOG", "/var/log/strata-top.log")  # override log target via STRATA_TOP_LOG=/path/to/file
HISTORY_LEN = 600  # ring-buffer samples per server (1 Hz -> 10 min)
HTTP_TIMEOUT_S = 3.0

# Default server list: strata-top.json next to the REAL script (user-editable,
# any number of servers: 1, 3, 6, 10, ...). Symlinks are resolved via realpath,
# so e.g. /root/strata-top.py -> /opt/strata-top/strata-top.py works.
# Override the path with --config FILE.
DEFAULT_CONFIG_PATH: str = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "strata-top.json")

SPARK_UNICODE = "▁▂▃▄▅▆▇█"
SPARK_ASCII = " .:-=+*#%@"

# Chart rendering constants
_MIN_CHART_VMAX = 50.0      # floor for Y-axis scale (avoids over-zoom on near-zero data)
_VMAX_EPS = 1e-9            # epsilon guard against division by zero when normalizing
_PARTIAL_CELL_FRAC = 0.08   # min fractional fill to draw a graded partial cell (render_area)

# TUI minimum geometry: below this the panels are illegible (and curses
# errors on tiny windows), so draw() shows a notice instead.
_MIN_TERM_W = 40
_MIN_TERM_H = 10

_GPU_STALE_S = 10.0         # GPU telemetry older than this gets a "(stale Ns)" marker

log = logging.getLogger("strata-top")


# --------------------------------------------------------------------------
# Host-wide RAM/CPU — one line above the panels (stdlib only, /proc)
# --------------------------------------------------------------------------

class HostStats:
    """Host-wide RAM and CPU from /proc. RAM: MemTotal-MemAvailable (the same
    semantics as Strata's own hardware sampler). CPU: busy % from the delta of
    /proc/stat between two samples; the first sample has no previous one, so
    CPU is None there (rendered as --)."""

    def __init__(self) -> None:
        self._prev: tuple[int, int] | None = None  # (idle+iowait, total) jiffies

    def sample(self) -> tuple[float | None, float | None, float | None]:
        """Returns (ram_used_gib, ram_total_gib, cpu_pct); None where unreadable."""
        ram_used = ram_total = None
        try:
            mem: dict[str, int] = {}
            with open("/proc/meminfo") as fh:
                for line in fh:
                    key, _, rest = line.partition(":")
                    if key in ("MemTotal", "MemAvailable"):
                        try:
                            mem[key] = int(rest.split()[0])  # kB
                        except (IndexError, ValueError):
                            pass
            if "MemTotal" in mem and "MemAvailable" in mem:
                ram_total = mem["MemTotal"] / 2 ** 20  # kB -> GiB
                ram_used = (mem["MemTotal"] - mem["MemAvailable"]) / 2 ** 20
        except OSError:
            pass
        cpu = None
        try:
            with open("/proc/stat") as fh:
                vals = [int(x) for x in fh.readline().split()[1:]]
            if len(vals) >= 5:
                cur = (vals[3] + vals[4], sum(vals))  # idle+iowait, total
                if self._prev is not None:
                    d_total = cur[1] - self._prev[1]
                    if d_total > 0:
                        cpu = 100.0 * (1.0 - (cur[0] - self._prev[0]) / d_total)
                self._prev = cur
        except (OSError, ValueError):
            pass
        return ram_used, ram_total, cpu


def host_line_text(host: tuple[float | None, float | None, float | None]) -> str:
    """`RAM 216.0/251.6 GiB · CPU 2.5%` — no graphics, no percent for RAM."""
    ram_used, ram_total, cpu = host
    ram = (f"{ram_used:.1f}/{ram_total:.1f} GiB"
           if ram_used is not None and ram_total else "--")
    cpu_s = f"{cpu:.1f}%" if cpu is not None else "--"
    return f"RAM {ram} · CPU {cpu_s}"


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ServerCfg:
    role: str
    config_path: str
    host: str
    port: int
    api_key: str
    model_name: str
    gpu_index: int


def _parse_gpu_index(args: list[str]) -> int:
    """Extract the value following a '--gpu' flag; 0 when absent/invalid."""
    for flag, value in zip(args, args[1:]):
        if flag == "--gpu":
            try:
                return int(value)
            except ValueError:
                return 0
    return 0


def load_server_cfg(role: str, path: str) -> ServerCfg:
    """Read host/port/api_key/model_name/--gpu from a Strata config JSON."""
    with open(path, encoding="utf-8") as fh:
        cfg: dict[str, Any] = json.load(fh)
    args: list[str] = [str(a) for a in cfg.get("args", [])]
    gpu_index = _parse_gpu_index(args)
    port = int(cfg.get("port", 0))
    if not 0 < port <= 65535:
        raise ValueError(f"{path}: missing or invalid 'port' (must be 1-65535)")
    # Strata configs carry a 'host' bind address; 0.0.0.0/:: mean "all
    # interfaces" — poll loopback instead so remote/odd binds still work.
    host = str(cfg.get("host") or "").strip()
    if host in ("", "0.0.0.0", "::", "[::]", "*"):
        host = "127.0.0.1"
    api_key = str(cfg.get("api_key", ""))
    if not api_key:
        log.warning("%s: empty 'api_key' in %s — requests will be unauthenticated",
                    role, path)
    return ServerCfg(
        role=role,
        config_path=path,
        host=host,
        port=port,
        api_key=api_key,
        model_name=str(cfg.get("model_name", f"server-{port}")),
        gpu_index=gpu_index,
    )


def load_servers(config_path: str | None) -> list[ServerCfg]:
    """Load the server list from --config FILE, else the default strata-top.json.

    The file holds {"servers": [{"role": ..., "config": ...}, ...]} and supports
    ANY number of entries (1, 3, 6, 10, ...). Comment keys ('//', '_...') ignored.
    """
    cfg_file = config_path or DEFAULT_CONFIG_PATH
    if not os.path.exists(cfg_file):
        raise SystemExit(
            f"server config not found: {cfg_file}\n"
            f"copy strata-top.json.sample from the repository to {cfg_file}, "
            f"edit it, or pass --config FILE")
    with open(cfg_file, encoding="utf-8") as fh:
        spec = json.load(fh)
    entries = [(str(e["role"]), str(e["config"])) for e in spec["servers"]]
    servers: list[ServerCfg] = []
    for role, srv_cfg in entries:
        try:
            servers.append(load_server_cfg(role, srv_cfg))
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            log.error("skipping %s (%s): %s", role, srv_cfg, exc)
    if not servers:
        raise SystemExit("no server configs loaded")
    return servers


# --------------------------------------------------------------------------
# Snapshot extraction from /metrics
# --------------------------------------------------------------------------

@dataclass
class Snapshot:
    ok: bool
    ts: float
    error: str | None = None
    live: dict[str, Any] = field(default_factory=dict)
    last_request: dict[str, Any] | None = None
    totals: dict[str, Any] = field(default_factory=dict)
    engine: dict[str, Any] = field(default_factory=dict)
    conv_cache: dict[str, Any] = field(default_factory=dict)
    prefill_max: float | None = None
    tok_max: float | None = None   # highest tok/s since strata-top start


def extract(metrics: dict[str, Any], ts: float) -> Snapshot:
    requests = metrics.get("requests") or []
    return Snapshot(
        ok=True,
        ts=ts,
        live=metrics.get("live") or {},
        last_request=requests[0] if requests else None,
        totals=metrics.get("totals") or {},
        engine=metrics.get("engine") or {},
        conv_cache=metrics.get("conversation_cache") or {},
    )


# --------------------------------------------------------------------------
# Collectors
# --------------------------------------------------------------------------

class MetricsCollector:
    """Polls /metrics per server in background threads; keeps ring buffers."""

    def __init__(self, servers: list[ServerCfg], interval: float) -> None:
        self.servers = servers
        self.interval = interval
        self._lock = threading.Lock()
        # State is keyed by server INDEX, not port: two entries may legitimately
        # point at the same host:port (different roles) without sharing state.
        self._latest: dict[int, Snapshot] = {}
        self._samples: dict[int, deque[tuple[float, float]]] = {
            i: deque(maxlen=HISTORY_LEN) for i in range(len(servers))
        }
        self._prefill_max: dict[int, float] = {i: 0.0 for i in range(len(servers))}
        # Session peak tok/s per server — survives the chart window scrolling
        # and idle periods, so the bar reference never collapses to 0.0/0.0.
        self._tok_max: dict[int, float] = {i: 0.0 for i in range(len(servers))}
        self._stop = threading.Event()

    def start(self) -> None:
        for i, srv in enumerate(self.servers):
            threading.Thread(target=self._poll_loop, args=(i, srv),
                             daemon=True, name=f"poll-{srv.port}-{i}").start()

    def stop(self) -> None:
        self._stop.set()

    def _poll_loop(self, idx: int, srv: ServerCfg) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            snap = self._fetch(srv)
            with self._lock:
                pf = snap.live.get("prefill_tok_s_mean") if snap.ok else None
                if pf and pf > self._prefill_max.get(idx, 0.0):
                    self._prefill_max[idx] = pf
                snap.prefill_max = self._prefill_max.get(idx) or None
                self._latest[idx] = snap
                tok = snap.live.get("tok_s") if snap.ok else None
                tok = float(tok or 0.0)
                if tok > self._tok_max.get(idx, 0.0):
                    self._tok_max[idx] = tok
                snap.tok_max = self._tok_max.get(idx) or None
                self._samples[idx].append((time.time(), tok))
            # Drift correction: a slow /metrics fetch must not make the next
            # poll fire immediately — keep the real period.
            self._stop.wait(max(0.0, self.interval - (time.monotonic() - t0)))

    def _fetch(self, srv: ServerCfg) -> Snapshot:
        url = f"http://{srv.host}:{srv.port}/metrics"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {srv.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
                data = json.load(resp)
            return extract(data, time.time())
        except (urllib.error.URLError, OSError, ValueError) as exc:
            # never log the key; exception text carries URL only
            log.warning("port %d unreachable: %s", srv.port, exc)
            return Snapshot(ok=False, ts=time.time(), error=str(exc))

    def latest(self) -> dict[int, Snapshot]:
        """Snapshot per server, keyed by server index."""
        with self._lock:
            return dict(self._latest)

    def samples(self, idx: int, limit: int) -> list[tuple[float, float]]:
        if limit <= 0:  # guard: [-0:] would silently return the WHOLE buffer
            return []
        with self._lock:
            return list(self._samples[idx])[-limit:]


@dataclass
class GpuStat:
    index: int
    name: str
    util: int | None          # None when nvidia-smi reports N/A for a field
    mem_used_mib: int | None
    mem_total_mib: int | None
    temp_c: int | None
    power_w: float | None
    ts: float = 0.0           # capture time (epoch s) — staleness indicator


class GpuMonitor:
    """Per-GPU telemetry via nvidia-smi (the /metrics hardware block is
    unreliable on :8008/:8009 — it reports GPU0/A100 there)."""

    def __init__(self, interval: float = 2.0) -> None:
        self.interval = interval
        self._lock = threading.Lock()
        self._stats: dict[int, GpuStat] = {}
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="gpu-monitor").start()

    def stop(self) -> None:
        self._stop.set()

    def refresh_once(self) -> None:
        """Single synchronous refresh (--once/--json). Keeps the last known
        stats when nvidia-smi fails transiently, like the background loop."""
        stats = self._query()
        if stats:
            with self._lock:
                self._stats = stats

    def _loop(self) -> None:
        while not self._stop.is_set():
            new_stats = self._query()
            with self._lock:
                # Replace only on real data: a transient nvidia-smi failure
                # makes _query() return {}, and we'd rather keep the last
                # known stats than flicker to "(nvidia-smi unavailable)".
                if new_stats:
                    self._stats = new_stats
            self._stop.wait(self.interval)

    def _query(self) -> dict[int, GpuStat]:
        cmd = [
            "nvidia-smi",
            "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
            "temperature.gpu,power.draw",
            "--format=csv,noheader,nounits",
        ]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=5, check=True).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("nvidia-smi failed: %s", exc)
            return {}
        def num(field: str, cast: Callable[[float], Any]) -> Any:
            """Parse one nvidia-smi field; 'N/A'/'[Not Supported]' -> None.
            Per-field parsing: a single unsupported value (e.g. power.draw on
            cards without a power sensor) no longer discards the whole row."""
            if not field or field.upper().startswith(("N/A", "[")):
                return None
            try:
                return cast(float(field))
            except ValueError:
                return None

        now = time.time()
        stats: dict[int, GpuStat] = {}
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 7:
                continue
            idx = num(parts[0], int)
            if idx is None:
                continue
            stats[idx] = GpuStat(
                index=idx, name=parts[1], util=num(parts[2], int),
                mem_used_mib=num(parts[3], int), mem_total_mib=num(parts[4], int),
                temp_c=num(parts[5], int), power_w=num(parts[6], float),
                ts=now,
            )
        return stats

    def get(self, index: int) -> GpuStat | None:
        with self._lock:
            return self._stats.get(index)


class Prober:
    """Optional synthetic load: tiny chat completion per server every N s so
    the live speedometer keeps working while idle. OFF by default — probe
    requests land in the servers' conversation cache/request history."""

    def __init__(self, servers: list[ServerCfg], interval: float) -> None:
        self.servers = servers
        self.interval = interval
        self._stop = threading.Event()

    def start(self) -> None:
        for srv in self.servers:
            threading.Thread(target=self._loop, args=(srv,), daemon=True,
                             name=f"probe-{srv.port}").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self, srv: ServerCfg) -> None:
        body = json.dumps({
            "model": srv.model_name,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
            "temperature": 0.0,
            "stream": False,
        }).encode()
        while not self._stop.is_set():
            req = urllib.request.Request(
                f"http://{srv.host}:{srv.port}/v1/chat/completions",
                data=body, method="POST",
                headers={"Authorization": f"Bearer {srv.api_key}",
                         "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    resp.read(64)
                log.debug("probe :%d ok", srv.port)
            except (urllib.error.URLError, OSError) as exc:
                log.warning("probe :%d failed: %s", srv.port, exc)
            self._stop.wait(self.interval)


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------

def fmt_num(value: Any, suffix: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:,.1f}{suffix}" if isinstance(value, float) else f"{value:,}{suffix}"
    return str(value)


def fmt_duration(seconds: float | None) -> str:
    if not seconds:
        return "—"
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return f"{d}d {h:02d}h {m:02d}m" if d else f"{h:02d}h {m:02d}m"


def sparkline(values: list[float], width: int, charset: str) -> str:
    if not values:
        return ""
    vals = values[-width:]
    vmax = max(max(vals), _MIN_CHART_VMAX)
    levels = len(charset)
    out = []
    for v in vals:
        idx = min(int(v / vmax * (levels - 1)), levels - 1)
        out.append(charset[idx])
    return "".join(out)


def render_bar(value: float, vmax: float, width: int, charset: str) -> str:
    """htop-style horizontal bar: filled portion proportional to value/vmax."""
    fill = charset[-1] if charset is SPARK_UNICODE else "@"
    empty = "░" if charset is SPARK_UNICODE else "."
    if vmax <= 0:
        vmax = 1.0
    filled = max(0, min(width, int(round(max(value, 0.0) / vmax * width))))
    return fill * filled + empty * (width - filled)


def render_area(values: list[float], height: int, width: int, charset: str) -> list[str]:
    """nvtop-style filled area chart; returns `height` rows (top -> bottom).

    Each sample is one column filled from the baseline up to its level; the
    topmost partial cell uses a graded block char. Left margin carries axis
    labels (vmax on top row, 0 on the bottom row)."""
    if height < 2 or width < 4 or not values:
        return []
    vals = values[-width:]
    vmax = max(max(vals), _MIN_CHART_VMAX)
    fill = charset[-1]
    label_w = 6
    rows: list[list[str]] = [[" "] * width for _ in range(height)]
    for x, v in enumerate(vals):
        level = max(0.0, min(float(v) / vmax, 1.0)) * height
        full = int(level)
        frac = level - full
        for r in range(height - 1, height - 1 - full, -1):
            if 0 <= r < height:
                rows[r][x] = fill
        if frac > _PARTIAL_CELL_FRAC:
            r = height - 1 - full
            if 0 <= r < height:
                rows[r][x] = charset[max(1, min(len(charset) - 1, int(frac * len(charset))))]
    out: list[str] = []
    for i, row in enumerate(rows):
        if i == 0:
            label = f"{vmax:>{label_w - 1}.0f} "
        elif i == height - 1:
            label = f"{0:>{label_w - 1}} "
        else:
            label = " " * label_w
        out.append(label + "".join(row))
    return out


_BRAILLE_LEFT = (0x01, 0x02, 0x04, 0x40)   # dots 1,2,3,7 — cell top->bottom
_BRAILLE_RIGHT = (0x08, 0x10, 0x20, 0x80)  # dots 4,5,6,8 — cell top->bottom


def render_braille(values: list[float], height: int, width: int,
                   vmax: float | None = None) -> list[str]:
    """nvtop-style smooth area chart drawn with braille dots.

    One cell carries 2 horizontal samples (left/right sub-column) and 4
    vertical dots -> 8x the resolution of block chars, so the top edge of
    the filled area reads as a smooth line instead of stairsteps. Newest
    sample sits at the right edge; missing history pads the left with 0.
    Returns `height` strings of length `width` (no axis labels)."""
    if height < 1 or width < 1 or not values:
        return []
    cap = width * 2
    vals = list(values)[-cap:]
    if len(vals) < cap:
        vals = [0.0] * (cap - len(vals)) + vals
    if vmax is None:
        vmax = max(max(vals), _MIN_CHART_VMAX)
    vmax = max(vmax, _VMAX_EPS)
    total_dots = height * 4
    rows: list[str] = []
    for r in range(height):
        base = (height - 1 - r) * 4  # dot-row index of this cell's bottom dot
        chars: list[str] = []
        for c in range(width):
            bits = 0
            for sub, col_bits in enumerate((_BRAILLE_LEFT, _BRAILLE_RIGHT)):
                fill_level = (vals[c * 2 + sub] / vmax) * total_dots
                for k in range(4):  # k=0 cell-top .. 3 cell-bottom
                    if base + (3 - k) + 0.5 <= fill_level:
                        bits |= col_bits[k]
            chars.append(chr(0x2800 + bits) if bits else " ")
        rows.append("".join(chars))
    return rows


def _row_identity(srv: ServerCfg, gpu: GpuStat | None) -> tuple[str, str]:
    """Row 1: identity only — kept short so the window can be narrow."""
    return (f"Port:{srv.port} ·  {srv.role} ·  {srv.model_name} ·  [GPU{srv.gpu_index}"
            + (f" {gpu.name}" if gpu else "") + "]", "yellow")


def _row_state(live: dict[str, Any], gpu: GpuStat | None, busy: bool,
               since: float | None) -> tuple[str, str]:
    """Row 2: engine state + GPU telemetry + engine uptime (last, after power).

    GPU data older than _GPU_STALE_S (nvidia-smi failing — GpuMonitor keeps
    the last known values) gets a "(stale Ns)" marker instead of silently
    showing outdated telemetry.
    """
    line = f"state={str(live.get('state') or 'idle')} ·  q={fmt_num(live.get('queued'))}"
    if gpu:
        vram = (f"{gpu.mem_used_mib / 1024:.1f}/{gpu.mem_total_mib / 1024:.1f}G"
                if gpu.mem_used_mib is not None and gpu.mem_total_mib else "—")
        pwr = f"{gpu.power_w:.0f}W" if gpu.power_w is not None else "—"
        line += (f" ·  util={fmt_num(gpu.util)}% ·  VRAM {vram}"
                 f" ·  {fmt_num(gpu.temp_c)}°C ·  {pwr}")
        age = time.time() - gpu.ts
        if age > _GPU_STALE_S:
            line += f" ·  (stale {age:.0f}s)"
    else:
        line += " ·  (nvidia-smi unavailable)"
    line += f" ·  up {fmt_duration(time.time() - since if since else None)}"
    return line, ("green" if busy else "cyan")


def _chart_rows(vals: list[float], samples: list[tuple[float, float]],
                width: int, charset: str, chart_h: int, busy: bool,
                interval: float) -> list[tuple[str, str]]:
    """nvtop-style chart: braille smooth area (unicode) or block fallback,
    plus a per-panel time axis underneath (left = oldest shown, right = now)."""
    y_label_w = 6
    chart_w = max(10, width - y_label_w - 1)
    vmax_win = max(vals) if vals else 0.0
    cvmax = max(vmax_win, _MIN_CHART_VMAX)
    chart_key = "green" if busy else "cyan"
    if charset is SPARK_UNICODE:
        body = render_braille(vals, chart_h, chart_w, cvmax)
    else:
        body = [row[y_label_w:] for row in
                render_area(vals, chart_h, chart_w, charset)]
    rows: list[tuple[str, str]] = []
    for i, line in enumerate(body):
        if i == 0:
            label = f"{cvmax:>5.0f} "
        elif i == len(body) - 1:
            label = f"{0:>5} "
        else:
            label = " " * y_label_w
        rows.append((label + line, chart_key))
    shown = samples[-chart_w * 2:]
    cap = chart_w * 2
    if len(shown) >= cap and len(shown) >= 2:
        window_s = int(shown[-1][0] - shown[0][0])
    else:
        # render_braille zero-pads the left when history is shorter than
        # the window; label the axis with the FULL window it displays.
        window_s = int((cap - 1) * interval)
    left_lab = f"-{window_s}s"
    axis = (left_lab
            + "·" * max(0, y_label_w + chart_w - len(left_lab) - 3)
            + "now")
    rows.append((axis[:width - 1], "dim"))
    return rows


def _row_throughput(live: dict[str, Any], tok_max: float | None,
                    width: int, charset: str, busy: bool) -> tuple[str, str]:
    """Row 4: stats + bar (chart-adjacent throughput only)."""
    tok_s = live.get("tok_s")
    mean = live.get("tok_s_mean")
    # Bar scale = session peak (highest tok/s since strata-top start), NOT the
    # chart-window max: the reference survives the peak scrolling out of the
    # window and idle periods, so it never collapses to 0.0/0.0. render_bar()
    # guards vmax <= 0 internally.
    bar_scale = tok_max or 0.0
    bar_w = max(10, min(40, width - 46))
    cur = float(tok_s) if tok_s else 0.0
    return (f"tok/s |{render_bar(cur, bar_scale, bar_w, charset)}| "
            f"{cur:6.1f}/{bar_scale:.1f} · avg now {fmt_num(mean)}",
            "green" if busy else "cyan")


def _row_progress(snap: Snapshot) -> tuple[str, str]:
    """Row 5: request progress (prefill/prefill-max/gen/elapsed)."""
    live = snap.live
    prefill = live.get("prefill_tok_s_mean")
    pmax = snap.prefill_max
    gen, gen_max = live.get("generated"), live.get("max_tokens")
    return (f"prefill {fmt_num(prefill, ' t/s') if prefill else '—'}"
            f" · prefill-max {fmt_num(pmax, ' t/s') if pmax else '—'}"
            f" · gen {fmt_num(gen)}/{fmt_num(gen_max)}"
            f" · {fmt_num(live.get('elapsed_s'), 's')}", "dim")


def _row_last(snap: Snapshot) -> tuple[str, Any]:
    """Row 6: last completed request — TTFT · drafts · hit · avg last · ctx.

    Returns (text, color) where color is a list of (text, color-key)
    segments: 'avg last' and 'ctx' render green, the rest stays dim.
    """
    req = snap.last_request
    if req:
        drafts_o = req.get("drafts_offered") or 0
        drafts_a = req.get("drafts_accepted") or 0
        draft_pct = f"{100.0 * drafts_a / drafts_o:.0f}%" if drafts_o else "—"
        # hit_rate: full engine precision (round(hits/lookups, 3)) — fmt_num
        # would round to 1 decimal and erase the 0.996 / 0.999 / 1.0
        # distinction (all would render as "1.0")
        hit_rate = req.get("hit_rate")
        hit_str = f"{hit_rate:.3f}" if hit_rate is not None else "—"
        head = (f"TTFT {fmt_num(req.get('first_engine_token_s'), 's')}"
                f" · drafts {draft_pct} · hit {hit_str} · ")
        avg = f"avg last: {fmt_num(req.get('decode_tok_s'), ' t/s')}"
    else:
        head = "TTFT — · drafts — · hit — · "
        avg = "avg last: —"
    ctx = _context_fill(snap)
    if ctx == "—":
        ctx = "ctx —"  # keep the field label visible when the engine reports nothing
    segments = [(head, "dim"), (avg, "green"), (" · ", "dim"), (ctx, "green")]
    return "".join(t for t, _ in segments), segments


def _context_fill(snap: Snapshot) -> str:
    """Context-window usage ("ctx …"), same semantics as the Strata monitor's
    Overview: the active request's prompt + generated tokens, else the last
    request's prompt + output tokens, against engine.max_context. "—" when
    the server reports nothing usable."""
    max_ctx = snap.engine.get("max_context") or snap.engine.get("context")
    used = None
    live = snap.live
    if str(live.get("state") or "").lower() in ("reading", "generating"):
        pt, gen = live.get("prompt_tokens"), live.get("generated")
        if pt is not None and gen is not None:
            used = pt + gen
    if used is None and snap.last_request:
        pt = snap.last_request.get("prompt_tokens")
        ot = snap.last_request.get("output_tokens")
        if pt is not None and ot is not None:
            used = pt + ot
    if used is None or not max_ctx:
        return "—"
    return f"ctx {fmt_num(used)}/{fmt_num(max_ctx)} ({100.0 * used / max_ctx:.0f}%)"


def _row_totals(snap: Snapshot) -> tuple[str, Any]:
    """Row 7: cumulative totals + MoE expert cache (bottom row).

    Same segment contract as _row_last: 'avg total' renders yellow,
    the rest of the row stays dim.
    """
    totals = snap.totals
    out_tok = totals.get("output_tokens") or 0
    decode_ms = totals.get("decode_ms") or 0
    avg_toks = f"{1000.0 * out_tok / decode_ms:.1f}" if decode_ms else "—"
    cc = snap.conv_cache
    cc_prompt = cc.get("prompt_tokens") or 0
    cc_reused = cc.get("reused_tokens") or 0
    reuse_pct = f"{100.0 * cc_reused / cc_prompt:.1f}%" if cc_prompt else "—"
    head = f"totals: {fmt_num(totals.get('requests'))} req · "
    avg = f"avg total {avg_toks} t/s"
    tail = f" · cache {reuse_pct}"
    slots, total = snap.engine.get("expert_slots"), snap.engine.get("experts")
    if slots is not None and total:
        tail += (f" ·  Experts in VRAM {fmt_num(slots)}/{fmt_num(total)}"
                 f" ({100.0 * slots / total:.0f}%)")
    segments = [(head, "dim"), (avg, "yellow"), (tail, "dim")]
    return "".join(t for t, _ in segments), segments


def panel_lines(srv: ServerCfg, snap: Snapshot | None,
                samples: list[tuple[float, float]], gpu: GpuStat | None,
                width: int, charset: str, chart_h: int,
                interval: float = 1.0) -> list[tuple[str, Any]]:
    """Return (text, color-key) rows for one server panel.

    The color-key is either a single key from COLOR_KEYS or a list of
    (text, color-key) segments painted left to right (row 6 uses this to
    highlight 'avg last' and 'ctx' in yellow).

    Compact layout (6 fixed rows + chart + time axis):
      1. identity         Port:8000 ·  MAIN ·  model ·  [GPU0 A100]
      2. state + GPU      state=idle ·  q=0 ·  util=0% ·  VRAM 39.0/40.0G ·  35°C ·  37W ·  up 20h 17m
      3. chart (chart_h rows) + time axis (-Ns···now)
      4. stats + bar      tok/s |███| 120.0/142 · avg now …
      5. request progress prefill … t/s · prefill-max … t/s · gen …/… · …s
      6. last request     TTFT … · drafts … · hit … · avg last: … t/s · ctx 10,857/300,000 (4%)
      7. totals           totals: … req · avg total … t/s · cache … · Experts in VRAM 2,336/10,240 (23%)

    Each row is built by a dedicated _row_*/_chart_rows helper; this function
    only orchestrates (maintainability).
    """
    if snap is None:
        return [(f"Port:{srv.port} ·  {srv.role} ·  {srv.model_name} ·  [starting…]", "dim")]
    if not snap.ok:
        age = time.time() - snap.ts
        return [(f"Port:{srv.port} ·  {srv.role} ·  {srv.model_name} ·  DOWN — {snap.error} "
                 f"(last attempt {age:.0f}s ago)", "red")]

    live = snap.live
    state = str(live.get("state") or "idle")
    busy = state not in ("idle", "", "None")
    vals = [v for _, v in samples]

    rows: list[tuple[str, str]] = [_row_identity(srv, gpu),
                                   _row_state(live, gpu, busy, snap.totals.get("since"))]
    if chart_h >= 2:
        rows.extend(_chart_rows(vals, samples, width, charset, chart_h,
                                busy, interval))
    rows.append(_row_throughput(live, snap.tok_max, width, charset, busy))
    rows.append(_row_progress(snap))
    rows.append(_row_last(snap))
    rows.append(_row_totals(snap))
    return rows


def help_lines() -> list[tuple[str, str]]:
    """Help page: English descriptions of every field shown in the panels.

    Rendered by run_tui's help view (press h). Kept compact so it fits a
    24-row terminal above the r:return footer. Returns (text, color-key)
    rows; color keys are a subset of COLOR_KEYS (cyan/yellow/dim).
    """
    width = 12  # metric-name column
    rows: list[tuple[str, str]] = [(f"Panel description - strata-top v{__version__}", "cyan")]

    def add(name: str, desc: str, indent: int = 0) -> None:
        rows.append((f"{' ' * indent}{name:<{width}}{desc}", "dim"))

    add("Port·role", "server port and function (MAIN / AUX / REVIEW)")
    add("model·GPU", "model loaded and the GPU (index/name) driving it")
    add("state", "engine state: idle | reading (prefill) | generating")
    add("q", "requests queued, waiting for a free slot")
    add("GPU", "utilization % · VRAM · temp · power (stale Ns = outdated)")
    add("up", "engine uptime (end of the state line)")
    add("tok/s bar", "current generation speed vs session peak (max since start)")
    add("avg now", "mean decode speed of the current request")
    add("prefill", "prompt-processing speed of the current request")
    add("prefill-max", "highest prefill speed this session (resets on restart)")
    add("gen·elapsed", "tokens generated / max_tokens · seconds into the request")
    rows.append(("last request: most recent completed request", "yellow"))
    add("TTFT", "time to first token (s)", indent=2)
    add("drafts", "speculative-decoding acceptance rate (%)", indent=2)
    add("hit", "MoE expert-cache hit rate (0-1): VRAM vs RAM/SSD", indent=2)
    add("avg last", "decode speed of the last completed request (t/s)", indent=2)
    add("ctx", "context-window fill: prompt+generated / max_context (%)", indent=2)
    rows.append(("totals:     cumulative since engine start", "yellow"))
    add("req·avg", "requests served · lifetime mean decode speed", indent=2)
    add("cache", "prompt/KV-cache reuse % (tokens served from cache)", indent=2)
    add("Experts", "MoE expert-cache slots in VRAM / total (%)", indent=2)
    return rows


# --------------------------------------------------------------------------
# Output modes
# --------------------------------------------------------------------------

def snapshot_dict(srv: ServerCfg, snap: Snapshot | None, gpu: GpuStat | None) -> dict[str, Any]:
    return {
        "role": srv.role,
        "port": srv.port,
        "model": srv.model_name,
        "gpu_index": srv.gpu_index,
        "ok": bool(snap and snap.ok),
        "error": snap.error if snap else "no data yet",
        "live": snap.live if snap else {},
        "last_request": snap.last_request if snap else None,
        "totals": snap.totals if snap else {},
        "gpu": ({"name": gpu.name, "util_pct": gpu.util,
                 "mem_used_mib": gpu.mem_used_mib, "mem_total_mib": gpu.mem_total_mib,
                 "temp_c": gpu.temp_c, "power_w": gpu.power_w,
                 "age_s": round(time.time() - gpu.ts, 1)} if gpu else None),
    }


def run_once(servers: list[ServerCfg], as_json: bool) -> bool:
    """Single snapshot of all servers. Returns True when every server answered
    (used as the --once/--json exit code for cron alerting)."""
    collector = MetricsCollector(servers, interval=0.5)
    gpu_mon = GpuMonitor()
    gpu_mon.refresh_once()  # single synchronous refresh
    host_mon = HostStats()
    host_mon.sample()  # seed the CPU delta baseline; the sample below spans the ~1.5 s window
    collector.start()
    try:
        time.sleep(1.5)
        latest = collector.latest()
        rows = [snapshot_dict(s, latest.get(i), gpu_mon.get(s.gpu_index))
                for i, s in enumerate(servers)]
        host_stats = host_mon.sample()
    finally:
        collector.stop()
    if as_json:
        print(json.dumps({"time": time.time(), "servers": rows}, indent=2, default=str))
        return all(r["ok"] for r in rows)
    print(host_line_text(host_stats))
    for row in rows:
        live = row["live"]
        if not row["ok"]:
            print(f":{row['port']} {row['role']:<6} {row['model']:<32} DOWN ({row['error']})")
            continue
        print(f":{row['port']} {row['role']:<6} {row['model']:<32} "
              f"state={live.get('state')} tok/s={fmt_num(live.get('tok_s'))} "
              f"avg_now={fmt_num(live.get('tok_s_mean'))} "
              f"gen={fmt_num(live.get('generated'))}/{fmt_num(live.get('max_tokens'))} "
              f"req={fmt_num(row['totals'].get('requests'))} "
              f"gpu={row['gpu']['util_pct'] if row['gpu'] else '?'}%")
    return all(r["ok"] for r in rows)


def run_plain(servers: list[ServerCfg], interval: float) -> None:
    collector = MetricsCollector(servers, interval=interval)
    gpu_mon = GpuMonitor()
    gpu_mon.refresh_once()  # synchronous first GPU query — no "gpu=n/a" flicker
    collector.start()
    gpu_mon.start()
    # Grace: let each poll thread finish its first /metrics attempt (success
    # OR failure — both store a snapshot) so the first pass prints real data
    # or DOWN instead of "waiting…" for every server.
    host_mon = HostStats()
    host_mon.sample()  # seed so the first pass already carries a CPU delta
    deadline = time.time() + HTTP_TIMEOUT_S + 0.5
    while time.time() < deadline and len(collector.latest()) < len(servers):
        time.sleep(0.05)
    try:
        while True:
            print(host_line_text(host_mon.sample()), flush=True)
            latest = collector.latest()
            for i, srv in enumerate(servers):
                snap = latest.get(i)
                gpu = gpu_mon.get(srv.gpu_index)
                if snap is None:
                    print(f":{srv.port} {srv.role} waiting…", flush=True)
                elif not snap.ok:
                    print(f":{srv.port} {srv.role} DOWN ({snap.error})", flush=True)
                else:
                    live = snap.live
                    if gpu:
                        vram = (f"{gpu.mem_used_mib / 1024:.1f}/{gpu.mem_total_mib / 1024:.1f}G"
                                if gpu.mem_used_mib is not None and gpu.mem_total_mib else "n/a")
                        pwr = f"{gpu.power_w:.0f}W" if gpu.power_w is not None else "n/a"
                        g = (f"gpu={fmt_num(gpu.util)}% vram={vram} "
                             f"{fmt_num(gpu.temp_c)}C {pwr}")
                    else:
                        g = "gpu=n/a"
                    print(f":{srv.port} {srv.role} {srv.model_name} state={live.get('state')} "
                          f"tok/s={fmt_num(live.get('tok_s'))} avg_now={fmt_num(live.get('tok_s_mean'))} "
                          f"{g}", flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()
        gpu_mon.stop()


# --------------------------------------------------------------------------
# TUI
# --------------------------------------------------------------------------

COLOR_KEYS = ("green", "yellow", "cyan", "red", "dim")


def run_tui(servers: list[ServerCfg], interval: float,
            probe_interval: float | None, chart_h_pref: int | None = None) -> None:
    try:
        locale.setlocale(locale.LC_ALL, "C.UTF-8")
    except locale.Error:
        pass  # system without C.UTF-8: keep the default locale; the charset
        # detection below still falls back to ASCII when needed
    charset = SPARK_UNICODE if "utf" in (sys.stdout.encoding or "").lower() or \
        "UTF" in os.environ.get("LANG", "") else SPARK_ASCII
    start_ts = time.time()

    collector = MetricsCollector(servers, interval=interval)
    gpu_mon = GpuMonitor()
    prober = Prober(servers, probe_interval) if probe_interval else None
    collector.start()
    gpu_mon.start()
    if prober:
        prober.start()

    def _sig(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    def _main(stdscr: "curses._CWindow") -> None:
        curses.curs_set(0)
        # Wake up often enough for keys to feel instant even with a slow
        # --interval; actual redraws are governed by the next_draw deadline.
        stdscr.timeout(int(max(0.05, min(interval, 0.2))) * 1000)
        pairs: dict[str, int] = {}
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            color_map = {"green": curses.COLOR_GREEN, "yellow": curses.COLOR_YELLOW,
                         "cyan": curses.COLOR_CYAN, "red": curses.COLOR_RED,
                         "dim": curses.COLOR_WHITE}
            for i, key in enumerate(COLOR_KEYS, start=1):
                curses.init_pair(i, color_map[key], -1)
                pairs[key] = curses.color_pair(i)

        help_mode = False  # False = generation view, True = help page
        host_mon = HostStats()

        def draw() -> None:
            stdscr.erase()
            h, w = stdscr.getmaxyx()
            if w < _MIN_TERM_W or h < _MIN_TERM_H:
                # Too small to render panels legibly (curses also errors on
                # tiny geometries) — say so instead of drawing a broken UI.
                # Short lines so the notice survives narrow terminals too.
                notice = [(f"Terminal too small: {w}x{h}", curses.A_BOLD),
                          (f"Need >= {_MIN_TERM_W}x{_MIN_TERM_H}.", curses.A_BOLD),
                          ("Resize, or use --plain / --once.", curses.A_DIM)]
                for y, (text, attr) in enumerate(notice):
                    if y < h:
                        stdscr.addnstr(y, 0, text, max(0, w - 1), attr)
                stdscr.refresh()
                return
            sep_char = "─" if charset is SPARK_UNICODE else "-"
            header = (f"{time.strftime('%H:%M:%S')} ·  interval={interval:g}s"
                      + (f" ·  PROBE={probe_interval:g}s" if probe_interval else "")
                      + f" ·  processes={len(servers)} ·  strata-top uptime {fmt_duration(time.time() - start_ts)}")
            stdscr.addnstr(0, 0, header, w - 1, curses.A_BOLD)
            if help_mode:
                stdscr.addnstr(1, 0, sep_char * (w - 1), w - 1, curses.A_DIM)
                # help page: English field descriptions; r:return at the bottom
                y = 2
                for text, key in help_lines():
                    if y >= h - 1:
                        break
                    stdscr.addnstr(y, 0, text, w - 1, pairs.get(key, 0))
                    y += 1
                footer = (f"q/Ctrl-C:quit · r:return · strata-top v{__version__}"
                          f" · (c) 2026 DocWeyr · MIT")
            else:
                # row 1: host-wide RAM/CPU (quantitative, no graphics); separator moves to row 2
                stdscr.addnstr(1, 0, host_line_text(host_mon.sample()), w - 1, 0)
                stdscr.addnstr(2, 0, sep_char * (w - 1), w - 1, curses.A_DIM)
                latest = collector.latest()
                # chart height: explicit --chart-h override, else auto-fit.
                # Per panel: 6 fixed rows (identity, state, stats+bar, prefill/gen,
                # last, totals) + (chart_h + 1 time-axis rows when charted) + 1 separator;
                # all panels must fit above the footer (row h-1).
                fixed_rows = 6  # identity, state+gpu, stats+bar, prefill/gen, last, totals
                if chart_h_pref is not None:
                    chart_h = max(0, chart_h_pref)
                else:
                    chart_h = (h - 4) // len(servers) - fixed_rows - 2
                    chart_h = min(8, max(0, chart_h))
                    if chart_h < 2:
                        chart_h = 0
                per_panel = fixed_rows + (chart_h + 1 if chart_h >= 2 else 0) + 1
                y = 3
                for i, srv in enumerate(servers):
                    if y + per_panel - 1 > h - 1:
                        break
                    snap = latest.get(i)
                    samples = collector.samples(i, 2 * (w - 6))
                    gpu = gpu_mon.get(srv.gpu_index)
                    for text, key in panel_lines(srv, snap, samples, gpu, w, charset,
                                                 chart_h, interval):
                        if isinstance(key, list):
                            # multi-segment row: paint each (text, color) pair
                            # left to right until the row is full
                            x = 0
                            for seg_text, seg_key in key:
                                if x >= w - 1:
                                    break
                                stdscr.addnstr(y, x, seg_text, w - 1 - x,
                                               pairs.get(seg_key, 0))
                                x += len(seg_text)
                        else:
                            stdscr.addnstr(y, 0, text, w - 1, pairs.get(key, 0))
                        y += 1
                    # separator after each panel (between panels + bottom border)
                    stdscr.addnstr(y, 0, sep_char * (w - 1), w - 1, curses.A_DIM)
                    y += 1
                footer = (f"q/Ctrl-C:quit · h:help · strata-top v{__version__}"
                          f" · (c) 2026 DocWeyr · MIT")
            stdscr.addnstr(h - 1, 0, footer, w - 1, curses.A_DIM)
            stdscr.refresh()

        next_draw = 0.0
        while True:
            now = time.time()
            if now >= next_draw:
                draw()
                next_draw = now + interval
            ch = stdscr.getch()
            if ch in (ord("q"), ord("Q"), 3):
                break
            if ch in (ord("h"), ord("H")):
                help_mode = True
                next_draw = 0.0  # redraw immediately on mode switch
            elif ch in (ord("r"), ord("R")):
                help_mode = False
                next_draw = 0.0
            elif ch == curses.KEY_RESIZE:
                next_draw = 0.0
            # getch returns -1 on timeout -> loop re-checks the draw deadline

    try:
        curses.wrapper(_main)
    except curses.error as exc:
        raise SystemExit(
            f"TUI unavailable ({exc}). Non-interactive shell? Use --plain or --once."
        ) from exc
    finally:
        collector.stop()
        gpu_mon.stop()
        if prober:
            prober.stop()


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def setup_logging(file_only: bool = False) -> None:
    handlers: list[logging.Handler] = [] if file_only else [logging.StreamHandler(sys.stderr)]
    try:
        handlers.append(logging.FileHandler(LOG_PATH))
    except OSError as exc:  # pragma: no cover — depends on /var/log perms
        if file_only:
            # TUI: stderr (or logging.lastResort) would corrupt the curses
            # screen — drop records silently instead. STRATA_TOP_LOG stays the
            # escape hatch for users who need a writable log target.
            handlers.append(logging.NullHandler())
        else:
            print(f"warning: cannot log to {LOG_PATH}: {exc}", file=sys.stderr)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="nvtop-style monitor for Strata servers")
    ap.add_argument("--interval", type=float, default=1.0, help="poll interval seconds (default 1.0)")
    ap.add_argument("--once", action="store_true", help="single plain-text snapshot and exit")
    ap.add_argument("--json", action="store_true", help="single JSON dump and exit")
    ap.add_argument("--plain", action="store_true", help="looping plain output (logs)")
    ap.add_argument("--probe", type=int, nargs="?", const=5, default=None, metavar="SEC",
                    help="synthetic probe request every SEC s (default 5); OFF unless given")
    ap.add_argument("--chart-h", type=int, default=None, metavar="ROWS",
                    help="area-chart height in rows (default: auto-fit to terminal)")
    ap.add_argument("--config", help='server-list override (default: strata-top.json beside the script)')
    ap.add_argument("--version", action="version", version=f"strata-top {__version__}")
    args = ap.parse_args()

    if args.interval <= 0:
        ap.error("--interval must be > 0")
    if args.probe is not None and args.probe <= 0:
        ap.error("--probe SEC must be > 0")

    setup_logging(file_only=not (args.once or args.json or args.plain))
    servers = load_servers(args.config)
    log.info("monitoring %d servers: %s", len(servers),
             ", ".join(f":{s.port}/{s.role}" for s in servers))

    exit_code = 0
    try:
        if args.json:
            exit_code = 0 if run_once(servers, as_json=True) else 1
        elif args.once:
            exit_code = 0 if run_once(servers, as_json=False) else 1
        elif args.plain:
            run_plain(servers, args.interval)
        else:
            run_tui(servers, args.interval, float(args.probe) if args.probe else None,
                    chart_h_pref=args.chart_h)
    except KeyboardInterrupt:
        pass
    # Cron/monitoring hook: non-zero exit when a --once/--json snapshot found
    # at least one DOWN server.
    sys.exit(exit_code)


if __name__ == "__main__":
    main()