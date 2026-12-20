#!/usr/bin/env bash
# Deploy the framework to the XIAO ESP32-S3 via mpremote.
#   scripts/deploy.sh [port]          normal deploy (config.json untouched)
#   scripts/deploy.sh port --config   also overwrites config.json
set -e
cd "$(dirname "$0")/.."
PORT="${1:-/dev/ttyACM1}"
FORCE_CFG="${2:-}"
MP=".venv/bin/mpremote"
[ -x "$MP" ] || { echo "missing .venv/mpremote: python3 -m venv .venv && .venv/bin/pip install mpremote"; exit 1; }

echo "== deploy to $PORT"
"$MP" connect "$PORT" mkdir :www >/dev/null 2>&1 || true
for f in epd.py net.py store.py httpclient.py sources.py render.py server.py main.py selftest.py wallpaper.py; do
  echo "  copying $f"
  "$MP" connect "$PORT" cp "$f" :"$f" >/dev/null
done
echo "  copying www/index.html"
"$MP" connect "$PORT" cp www/index.html :www/index.html >/dev/null

if [ "$FORCE_CFG" = "--config" ]; then
  echo "  copying config.json (forced)"
  "$MP" connect "$PORT" cp config.json :config.json >/dev/null
elif "$MP" connect "$PORT" ls : 2>/dev/null | grep -q "config.json"; then
  echo "  config.json present on device: untouched (use --config to force)"
else
  echo "  copying config.json (new, none present)"
  "$MP" connect "$PORT" cp config.json :config.json >/dev/null
fi

# local wifi.json (in .gitignore): if present it is uploaded to the device
if [ -f wifi.json ]; then
  echo "  copying wifi.json (local, in .gitignore)"
  "$MP" connect "$PORT" cp wifi.json :wifi.json >/dev/null
fi

echo "== reset and start"
"$MP" connect "$PORT" reset >/dev/null 2>&1 || true
echo "done. Live console: .venv/bin/python3 tools/monitor.py $PORT 30"
