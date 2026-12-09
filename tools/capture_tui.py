#!/usr/bin/env python3
"""Capture strata-top TUI screen via PTY + pyte (terminal emulator).

Usage: capture_tui.py <main|help> <out.txt>
  main: run with --probe 5, capture after 32 s of live data
  help: run, send 'h' after 10 s, capture the help page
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

COLS = 110
ROWS = 45
# TUI binary: env override, else the repo checkout this script lives in
APP = os.environ.get("STRATA_TOP_BIN", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "strata-top.py"))


def read_until(stream, master, deadline):
    """Feed PTY output into the emulator until deadline."""
    while time.time() < deadline:
        r, _, _ = select.select([master], [], [], 0.2)
        if master in r:
            try:
                data = os.read(master, 65536)
            except OSError:
                return
            if not data:
                return
            stream.feed(data.decode("utf-8", errors="replace"))


def capture(mode: str, out_path: str) -> None:
    cmd = [APP, "--probe", "5"] if mode == "main" else [APP]
    total_s = int(sys.argv[3]) if len(sys.argv) > 3 else (32 if mode == "main" else 13)
    key_after = None if mode == "main" else 10

    screen = pyte.Screen(COLS, ROWS)
    stream = pyte.Stream(screen)

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))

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
        if slave > 2:
            os.close(slave)
        os.environ["TERM"] = "xterm-256color"
        os.environ["LANG"] = "C.UTF-8"
        os.execvp(cmd[0], cmd)
        os._exit(127)

    os.close(slave)
    start = time.time()
    key_sent = key_after is None
    while True:
        elapsed = time.time() - start
        if not key_sent and elapsed >= key_after:
            os.write(master, b"h")
            key_sent = True
        if elapsed >= total_s:
            break
        r, _, _ = select.select([master], [], [], 0.2)
        if master in r:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            stream.feed(data.decode("utf-8", errors="replace"))

    read_until(stream, master, time.time() + 2.0)  # drain

    os.kill(pid, signal.SIGINT)
    try:
        end = time.time() + 5
        while time.time() < end:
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

    lines = ["".join(row).rstrip() for row in screen.display]
    while lines and not lines[-1]:
        lines.pop()
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{mode}: saved {out_path} ({len(lines)} rows x {COLS} cols)")


if __name__ == "__main__":
    capture(sys.argv[1], sys.argv[2])
