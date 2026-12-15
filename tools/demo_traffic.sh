#!/usr/bin/env bash
# Short demo traffic generator for strata-top screenshots (~85 s).
#
# SECURITY: the API key is NEVER passed via curl argv (it would be visible in
# `ps` / /proc/*/cmdline to every local user) — it goes into a temporary curl
# config file (-K, mode 0600, removed by trap on exit).
set -u
# The API key is read at runtime from a Strata config JSON (single source of
# truth) — it is never stored in this repo. STRATA_KEY_CONFIG is REQUIRED:
#   STRATA_KEY_CONFIG=/path/to/your/strata-config.json bash tools/demo_traffic.sh
KEY_CONFIG="${STRATA_KEY_CONFIG:-}"
if [ -z "$KEY_CONFIG" ] || [ ! -f "$KEY_CONFIG" ]; then
  echo "ERROR: STRATA_KEY_CONFIG must point to an existing Strata config JSON (with api_key)" >&2
  exit 1
fi
KEY=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["api_key"])' "$KEY_CONFIG") \
  || { echo "ERROR: cannot read api_key from $KEY_CONFIG" >&2; exit 1; }
HDRS=$(mktemp) || exit 1
chmod 600 "$HDRS"
trap 'rm -f "$HDRS"' EXIT
{
  printf 'header = "Content-Type: application/json"\n'
  printf 'header = "Authorization: Bearer %s"\n' "$KEY"
} > "$HDRS"
end=$((SECONDS + 85))
while [ "$SECONDS" -lt "$end" ]; do
  for entry in "8000 qwen4-35b-a3b-ud-q8_k_xl" "8009 qwen4-35b-a3b-ud-q4_k_m" "8008 qwen3.8-flash-next-ud-q4_k_xl"; do
    set -- $entry
    port="$1"; model="$2"
    curl -s -m 40 -K "$HDRS" "http://127.0.0.1:${port}/v1/chat/completions" \
      -d "{\"model\":\"${model}\",\"messages\":[{\"role\":\"user\",\"content\":\"Write exactly 80 words about the sea.\"}],\"max_tokens\":120,\"temperature\":0.8}" \
      -o /dev/null &
  done
  sleep 7
done
wait
echo "demo traffic done"
