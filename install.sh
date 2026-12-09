#!/usr/bin/env bash
#
# install.sh — installer for strata-top (nvtop-style monitor for Strata servers).
# v0.8 · Copyright (c) 2026 DocWeyr · 2026-12-09 · MIT License (see LICENSE).
# Companion monitor for Strata — https://github.com/Niko1221/Strata (independent tool).
#
# strata-top has ZERO third-party dependencies: it needs only python3 (standard
# library, including the curses module). nvidia-smi is OPTIONAL (GPU telemetry
# only). This installer checks prerequisites and copies the app into place.
#
# It is safe to re-run (idempotent) and NEVER overwrites an existing
# strata-top.json at the destination (your edits are preserved).
#
# Usage:
#   sudo ./install.sh
#   sudo INSTALL_DIR=/opt/strata-top BIN_LINK=/usr/local/bin/strata-top ./install.sh
#
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/strata-top}"
BIN_LINK="${BIN_LINK:-/usr/local/bin/strata-top}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_PY="$SCRIPT_DIR/strata-top.py"
SRC_JSON="$SCRIPT_DIR/strata-top.json.sample"
LOG_FILE="/var/log/strata-top.log"

C_GREEN='\033[1;32m'; C_YELLOW='\033[1;33m'; C_RED='\033[1;31m'; C_RESET='\033[0m'
log()  { printf "${C_GREEN}[install]${C_RESET} %s\n" "$*"; }
warn() { printf "${C_YELLOW}[warn]${C_RESET} %s\n" "$*"; }
err()  { printf "${C_RED}[error]${C_RESET} %s\n" "$*" >&2; }
die()  { err "$*"; exit 1; }

# --- 1. source file present -------------------------------------------------
[[ -f "$SRC_PY" ]] || die "strata-top.py not found next to this installer (looked in: $SCRIPT_DIR)"

# --- 2. python3 + version ---------------------------------------------------
command -v python3 >/dev/null 2>&1 || die "python3 not found — install Python 3.9+ first"
PY_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
  || die "python3 >= 3.9 required (found $PY_VER)"
log "python3 $PY_VER OK"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || warn "python3 $PY_VER is below the recommended 3.11 — strata-top should still work"

# --- 3. curses (Python stdlib on Linux) ------------------------------------
python3 -c 'import curses' 2>/dev/null \
  || die "python3 'curses' module missing — reinstall python3 with _curses support"
log "curses module OK"

# --- 4. nvidia-smi (optional, GPU telemetry only) --------------------------
if command -v nvidia-smi >/dev/null 2>&1; then
  log "nvidia-smi OK (GPU telemetry enabled)"
else
  warn "nvidia-smi not found — GPU stats disabled (tok/s, hit, cache, drafts still work)"
fi

# --- 5. install the app -----------------------------------------------------
mkdir -p "$INSTALL_DIR" || die "cannot create $INSTALL_DIR (try: sudo ./install.sh)"
install -m 0755 "$SRC_PY" "$INSTALL_DIR/strata-top.py"
log "installed $INSTALL_DIR/strata-top.py"

DST_JSON="$INSTALL_DIR/strata-top.json"
if [[ -e "$DST_JSON" ]]; then
  warn "$DST_JSON already exists — keeping it (not overwriting your config)"
elif [[ -f "$SRC_JSON" ]]; then
  install -m 0644 "$SRC_JSON" "$DST_JSON"
  log "installed $DST_JSON (from strata-top.json.sample)"
else
  cat > "$DST_JSON" <<'JSON'
{
  "//": "strata-top.json - server list read by strata-top at startup.",
  "_howto": [
    "Add one object per Strata server inside 'servers':",
    "  {\"role\": <label>, \"config\": <absolute path to that server's Strata JSON config>}",
    "strata-top reads port / api_key / model_name / --gpu from each config file.",
    "Any number of servers works (1, 3, 6, 10, ...). Restart strata-top after editing.",
    "Keys named '//' or '_...' are comments and are ignored."
  ],
  "servers": []
}
JSON
  chmod 0644 "$DST_JSON"
  log "created $DST_JSON from template"
fi

# --- 6. convenience symlink -------------------------------------------------
mkdir -p "$(dirname "$BIN_LINK")" 2>/dev/null || true
if ln -sf "$INSTALL_DIR/strata-top.py" "$BIN_LINK" 2>/dev/null; then
  log "symlinked $BIN_LINK -> $INSTALL_DIR/strata-top.py"
else
  warn "could not create symlink $BIN_LINK (try: sudo ./install.sh)"
fi

# --- 7. log file ------------------------------------------------------------
if touch "$LOG_FILE" 2>/dev/null; then
  # keep environment details (URLs/paths from error messages) out of reach of
  # other local users; the log never contains API keys, but why risk details
  chmod 0640 "$LOG_FILE" 2>/dev/null || warn "could not chmod 0640 $LOG_FILE"
  log "log file ready: $LOG_FILE (mode 0640)"
else
  warn "cannot write $LOG_FILE — strata-top will log to stderr only (or fix permissions)"
fi

# --- done -------------------------------------------------------------------
printf "\n"
log "DONE. Next steps:"
printf "  1. edit %s\n" "$DST_JSON"
printf "     (set each 'config' path to a Strata server config on THIS machine)\n"
printf "  2. run:  %s\n" "$BIN_LINK"
printf "  3. in the TUI: 'h' = field reference, 'r' = back, 'q' = quit\n"