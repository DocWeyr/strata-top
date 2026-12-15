#!/usr/bin/env python3
"""Concurrent load test for the local Strata servers.

Sends N parallel chat-completion requests to each server AT THE SAME TIME
(all ports run concurrently) and reports per-server wall time, throughput
and errors. Stdlib only — no external dependencies.

API keys are read from the server config JSONs at runtime (never hardcoded).

Usage:
    ./load-test.py                          # 8/2/2 requests, 300 max_tokens
    ./load-test.py --requests 4 --max-tokens 200
    ./load-test.py --ports 8000 8009
"""
from __future__ import annotations

import argparse
import json
import logging
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("load-test")

# port -> config JSON (holds api_key + model name)
SERVER_CONFIGS: dict[int, Path] = {
    8000: Path("/opt/strata-qwen4/strata-qwen4-q8kxl-8000.json"),
    8008: Path("/opt/strata/strata-ud-q4_k_xl-8008.json"),
    8009: Path("/opt/strata-qwen4/strata-qwen4-q4km-8009.json"),
}
# default parallel requests per port (matches engine slot counts)
DEFAULT_REQUESTS: dict[int, int] = {8000: 8, 8008: 2, 8009: 2}

PROMPT = ("Write a detailed essay about the history of computing, from "
          "mechanical calculators to modern AI accelerators.")


@dataclass
class Result:
    """Outcome of one server's load batch."""
    port: int
    ok: int = 0
    errors: list[str] = field(default_factory=list)
    tokens: int = 0
    wall_s: float = 0.0


def _load_cfg(port: int) -> dict[str, Any]:
    path = SERVER_CONFIGS[port]
    if not path.is_file():
        raise FileNotFoundError(f"config for :{port} missing: {path}")
    return json.loads(path.read_text())


def _one_request(port: int, key: str, model: str, max_tokens: int,
                 timeout: float) -> tuple[bool, int, str]:
    """Single chat completion; returns (ok, completion_tokens, detail)."""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": max_tokens,
        "temperature": 0.7,
        "stream": False,
    }).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"},
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return False, 0, f"{type(exc).__name__}: {exc}"[:140]
    usage = data.get("usage") or {}
    toks = int(usage.get("completion_tokens") or 0)
    return True, toks, f"{time.monotonic() - t0:.1f}s"


def run_server(port: int, n: int, max_tokens: int, timeout: float) -> Result:
    """Fire n concurrent requests at one server; all ports run in parallel."""
    cfg = _load_cfg(port)
    key = str(cfg["api_key"])
    model = str(cfg.get("model_name") or cfg.get("model") or "local")
    res = Result(port=port)
    log.info(":%d firing %d requests (max_tokens=%d)", port, n, max_tokens)
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=n) as ex:
        futs = [ex.submit(_one_request, port, key, model, max_tokens, timeout)
                for _ in range(n)]
        for f in as_completed(futs):
            ok, toks, detail = f.result()
            if ok:
                res.ok += 1
                res.tokens += toks
            else:
                res.errors.append(detail)
    res.wall_s = time.monotonic() - t0
    log.info(":%d done ok=%d err=%d tokens=%d wall=%.1fs",
             port, res.ok, len(res.errors), res.tokens, res.wall_s)
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ports", nargs="*", type=int, default=sorted(SERVER_CONFIGS),
                    help="ports to load (default: all three)")
    ap.add_argument("--requests", type=int, default=0,
                    help="uniform parallel requests per port (default: per-port map)")
    ap.add_argument("--max-tokens", type=int, default=300)
    ap.add_argument("--timeout", type=float, default=600.0,
                    help="per-request timeout in seconds (default 600)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    ports = [p for p in args.ports if p in SERVER_CONFIGS]
    if not ports:
        log.error("no known ports selected: %s", args.ports)
        return 2
    counts = {p: (args.requests or DEFAULT_REQUESTS.get(p, 2)) for p in ports}
    log.info("load test: %s, max_tokens=%d — all ports fire simultaneously",
             ", ".join(f":{p}x{counts[p]}" for p in ports), args.max_tokens)

    results: list[Result] = []
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(ports)) as ex:
        futs = [ex.submit(run_server, p, counts[p], args.max_tokens, args.timeout)
                for p in ports]
        for f in as_completed(futs):
            results.append(f.result())
    total_wall = time.monotonic() - t0

    print()
    hdr = f"{'port':>6} {'ok':>4} {'err':>4} {'tokens':>8} {'wall_s':>8} {'tok/s':>8}"
    print(hdr)
    print("-" * len(hdr))
    for r in sorted(results, key=lambda x: x.port):
        rate = r.tokens / r.wall_s if r.wall_s else 0.0
        print(f"{r.port:>6} {r.ok:>4} {len(r.errors):>4} {r.tokens:>8} "
              f"{r.wall_s:>8.1f} {rate:>8.1f}")
        for e in r.errors[:3]:
            print(f"       error: {e}")
    print(f"total wall: {total_wall:.1f}s")
    return 0 if all(not r.errors for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())