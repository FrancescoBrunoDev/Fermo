# Fermo — lists on the WeAct 3.7" e-paper (240x416) on XIAO ESP32-S3

**All-on-micro** framework: the Seeed XIAO ESP32-S3 is an autonomous
appliance that hosts the web interface by itself, queries data sources and
draws lists on the e-ink panel (UC8253 driver from the original project,
see `epd.py` and the "technical findings" below).

```
   XIAO ESP32-S3  ·  WiFi  ·  web server :80  ·  source poll  ·  framebuf
        │
        ├── Lists configurable from UI (http://<device-ip>/)
        ├── Automatic rotation among enabled lists
        └── Push notifications via POST /api/push
```

## Data sources (source registry — extensible)

| type | what it does | config |
|---|---|---|
| `snapmaker` | print status from **SnapMaker U1** Moonraker (Klipper): state, file, %, layer, ETA, temperatures | host + port (e.g. `192.168.188.93:7125`) |
| `opencode` | **OpenCode Go** plan usage: % remaining per window (5h/week/month) from `opencode.ai/zen/go/v1/usage` with API key; consumption bar (full = budget used) and reset of each window. The device calls the API directly (SNI in httpclient.py, IPs cached at boot for flaky DNS) | api_key |
| `notifications` | **push** notifications received by the device (see /api/push) | max |
| `clock` | local date/time (NTP + European DST) | — |
| `static` | fixed text | text, big |
| `wallpaper` | fullscreen 1-bit image from flash (uploaded via web UI) | slots |

To add a source: 1) entry in `SCHEMA` (declared fields generate
the form in the UI), 2) `_fetch_<type>` function in `sources.py` that returns
a normalized "view" `{title, big, pct, progress, lines, err}`.
Rendering, UI and rotation are automatic.

## Setup

```bash
# venv + tools (one time)
python3 -m venv .venv && .venv/bin/pip install mpremote

# WiFi credentials: create wifi.json (in .gitignore!)
#   {"ssid": "YourNetwork", "pass": "secret"}

# deploy to /dev/ttyACM1 (XIAO) and reboot
scripts/deploy.sh /dev/ttyACM1
```

At first boot without `wifi.json` the device opens the **fermo-setup** AP
(password `fermo-setup`) and shows the portal address on the display:
connect and enter credentials, it restarts and connects.
Alternatively fill `wifi.json` and redeploy.

## Web interface (from phone or PC: `http://<ip>/`)

"Paper and ink" style (reference: `UI-Reference/`, Dribbble shot
"Crypto wallet" by Suruchi Sati): dark hero panel with live display
preview, cards on warm paper, large numbers.

- **Lists**: create/reorder/delete, enable for rotation, duration (dwell)
- **Items**: add by type (form fields are generated from schema),
  reorder, delete
- **Preview**: canvas with the real display buffer (poll every 7 s)
- **Activity**: refresh, uptime, notifications; "Force display update"
- **Test push** from hero to test notifications
- **Device**: name, default rotation, source poll, prime every N
  refresh (anti-ghosting), secret for /api/push
- **Wallpaper**: upload BMP files (1-bit or 24-bit), decoded with
  Floyd-Steinberg dithering and saved to flash slots

## Device API (port 80)

| endpoint | description |
|---|---|
| `GET /api/config` / `POST /api/config` | read/save entire config (atomic on flash) |
| `GET /api/sources` | source types + field schema |
| `GET /api/status` | ip, rssi, uptime, current list, heap, ... |
| `GET /api/frame` | display buffer in base64 (240x416, 30 bytes/row, pixel x = bit x%8, bit 1 = black) |
| `POST /api/show {"list": id}` | show a list immediately |
| `POST /api/refresh` | force redraw |
| `POST /api/push {title, body, secret?}` | add a notification (max 10, persists) |
| `GET /api/notifications` | received notifications |
| `GET /api/wallpaper` | list wallpaper slots on flash |
| `POST /api/wallpaper?slot=N` | upload BMP (decoded and saved as raw 1-bit) |
| `DELETE /api/wallpaper?slot=N` | delete wallpaper slot |
| `POST /api/wifi {ssid, pass}` | (setup AP only) save and restart |

To send a **push notification** from any script or agent:
```
curl -X POST http://192.168.188.71/api/push \
  -H 'Content-Type: application/json' \
  -d '{"title": "build ready", "body": "all tests green"}'
```

The device calls opencode.ai directly: TLS works thanks to
SNI (`server_hostname` in `httpclient.py`) and flaky DNS is covered
by the IP cache (`httpclient.warm` at boot + last-good fallback).
No external dependencies.

## How the firmware works

- `main.py` — App: config/boot/cooperative loop (server, source poll,
  rendering if content changes — sha256 hash of the view — rotation of
  enabled lists, 300 s watchdog, WiFi reconnection, NTP every 6 h).
- `server.py` — minimal HTTP: serves the UI (`www/index.html`) and APIs;
  accepts non-blocking inside the loop.
- `sources.py` — source registry + schema + fetchers → normalized "view".
- `render.py` — view → framebuf: header (centered clock), widget layout
  on 3-zone vertical grid (span 1-3 per widget), adaptive per-widget
  layout, footer.
- `net.py` — WiFi, setup AP, SNTP + EU DST, hostname `fermo`.
- `httpclient.py` — GET http/https with timeout, redirect, chunked.
- `epd.py` — UC8253 driver (unchanged from original project).
- `store.py` — JSON load/save with atomic write.
- `wallpaper.py` — BMP decoder (24-bit/1-bit → raw 1-bit with
  Floyd-Steinberg dithering) + flash slot management.

Display behavior: full refresh (~2.5 s) only when content
changes (or on list change); `prime` (anti-ghosting black pass) at first
refresh and every N (default 8); adaptive anti-ghosting forces prime
when too many pixels changed; the clock in header moves the screen at
minute change.

## Useful commands

```bash
# live serial console (without stopping main.py)
.venv/bin/python3 tools/monitor.py /dev/ttyACM1 30

# sample status via API
.venv/bin/python3 tools/pollstatus.py http://192.168.188.71/api/status 6 10

# rendering self-test (3 test screens, base64 dump)
.venv/bin/mpremote connect /dev/ttyACM1 exec "import selftest; selftest.run()" \
  | .venv/bin/python3 tools/preview.py - -o /tmp/frame.png

# original graphics demo
.venv/bin/mpremote connect /dev/ttyACM1 exec "import demo; demo.main()"

# restore MicroPython firmware (original project image)
.venv/bin/esptool --chip esp32s3 --port /dev/ttyACM1 erase_flash
```

## Wiring (XIAO ↔ WeAct module)

| WeAct module | XIAO | GPIO |
|---|---|---|
| SDA (MOSI) | D10 | GPIO9 |
| SCL (SCK) | D8 | GPIO7 |
| CS | D1 | GPIO2 |
| DC | D3 | GPIO4 |
| RES | D4 | GPIO5 |
| BUSY | D5 | GPIO6 |

## Technical findings (all verified on the panel)

1. **MicroPython v1.29.0 bug on XIAO ESP32-S3**: `machine.SPI` hardware
   hard faults on first `write()` (likely DMA/PSRAM interaction).
   → the driver uses **`machine.SoftSPI`** (bit-bang ~300 kbps: full
   12480-byte RAM refresh takes ~350 ms, irrelevant).
2. **UC8253 protocol**: init PSR `0x00 0xD7 0x0E` + CDI `0x50 0x47`;
   new RAM `0x13` (bit 1 = black); refresh via CCSET `0xE0 0x02` +
   TSSET `0xE5 0x53` ("slow update" waveform), power on `0x04`, refresh
   `0x12`, power off `0x02`.
3. **Glass mounted "upside down"** relative to the connector: the driver
   applies vertical flip + bit order inversion per byte.
4. **Ghosting**: with `display(prime=True)` a full-black pass
   resyncs the panel (~3 s extra).
5. **`time.ticks_diff` is 30-bit signed**: never use out-of-range
   sentinels like `-10**9` (diff comes back negative: poll started
   after ~74 s).
6. **`socket.getaddrinfo`** returns `(family, type, proto, canon,
   sockaddr)`: the family for `socket.socket()` is `info[0]`, the sockaddr
   `info[-1]` — confusing the two gives "can't convert str to int".
7. **U1 Moonraker** (`:7125`) responds without auth to
   `/printer/objects/query?print_stats&virtual_sdcard&display_status&extruder&heater_bed`
   — direct poll from ESP32.

## Files

- `main.py` `net.py` `store.py` `httpclient.py` `sources.py` `render.py`
  `server.py` `epd.py` `wallpaper.py` — firmware
- `www/index.html` — UI (single file, no external dependencies)
- `config.json` — default lists · `wifi.json` — WiFi (gitignored)
- `notifications.json` — push notifications (created at runtime, gitignored)
- `selftest.py` `demo.py` `diag.py` — visual tests
- `scripts/deploy.sh` — deploy via mpremote (wifi.json if present;
  config.json overwritten only with `--config`)
- `tools/preview.py` — buffer → ASCII/PNG · `tools/monitor.py` — serial
  console · `tools/pollstatus.py` — samples /api/status
- `force_boot.py` `analyze_photo.py` `diag.py` — original utilities
