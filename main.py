# Fermo: framework for lists to show on the WeAct 3.7" e-paper.
#
# The XIAO ESP32-S3 is autonomous: it hosts the web interface (configure
# lists), queries sources (printer, OpenCode Go, clock, push notifications)
# and draws on the 240x416 panel.
#
# Files: epd.py (driver), net.py (wifi/NTP), httpclient.py, sources.py
# (sources), render.py (drawing), server.py (web), www/index.html (UI),
# config.json (lists), wifi.json (credentials, via AP or manual).

import gc
import machine
import time
import uhashlib
import ubinascii

import epd
import net
import render
import sources
import store
from server import Server

VERSION = "1.0"
CONFIG_FILE = "config.json"
NOTIF_FILE = "notifications.json"
NOTIF_MAX = 10

DEFAULT_CONFIG = {
    "name": "fermo",
    "rotate_seconds": 45,
    "poll_seconds": 20,
    "prime_every": 8,
    "ghost_threshold": 15,
    "rotation_paused": False,
    "push_secret": "",
    "lists": [
        {"id": "print", "title": "3D Print", "enabled": True, "dwell": 60,
         "items": [{"type": "snapmaker", "name": "U1",
                    "host": "192.168.188.93", "port": 7125}]},
        {"id": "credits", "title": "OpenCode Go", "enabled": False, "dwell": 45,
         "items": [{"type": "opencode", "name": "Go",
                    "api_key": ""}]},
        {"id": "clock", "title": "Clock", "enabled": True, "dwell": 30,
         "items": [{"type": "clock"}]},
    ],
}


def _deepcopy(d):
    return eval(repr(d))  # small JSON structures: it's the most compact way


class App:
    def __init__(self):
        self.config = store.load(CONFIG_FILE)
        if not isinstance(self.config, dict) or not isinstance(self.config.get("lists"), list):
            self.config = _deepcopy(DEFAULT_CONFIG)
            store.save(CONFIG_FILE, self.config)
        self.notifications = store.load(NOTIF_FILE, []) or []
        if not isinstance(self.notifications, list):
            self.notifications = []
        self.epd = epd.EPD_3in7()
        self.epd.init()
        self.srv = Server(self)
        self.ap_mode = False
        self.ip = ""
        self.cur = 0
        self.good = {}          # (list_id, idx) -> (view, ts_last_good_data)
        self.views = []         # current views of the active list
        self.last_hash = None
        self.force = False
        self.dirty = True
        self.need_prime = True   # first refresh resyncs the panel
        self.last_poll_ms = None      # None = poll immediately (never use sentinel
        self.last_wifi_try_ms = None   # out of range: ticks_diff is 30-bit)
        self.last_switch_ms = time.ticks_ms()
        self.refreshes = 0
        self.last_refresh_hhmm = ""
        self.boot_ms = time.ticks_ms()
        self.wdt = None
        self.prev_buf = None   # previous framebuffer: ghosting detection
        self.wallpaper_idx = {}  # list_id -> current wallpaper slot index
        # Next-list button on D7 (GPIO44), active LOW with internal pull-up.
        # Button connects GPIO44 to GND when pressed.
        self.btn = None
        self.btn_prev = False
        self.btn_last_ms = 0
        try:
            from machine import Pin
            self.btn = Pin(44, Pin.IN, Pin.PULL_UP)
            print("main: next-list button on GPIO44 (D7)")
        except Exception as e:
            print("main: button init failed:", e)

    # ---------- config / lists ----------

    def lists(self):
        return self.config.get("lists", [])

    def enabled_idx(self):
        return [i for i, l in enumerate(self.lists()) if l.get("enabled", True)]

    def cur_list(self):
        ls = self.lists()
        if ls and 0 <= self.cur < len(ls):
            return ls[self.cur]
        return {"id": "?", "title": "?", "items": []}

    def source_types(self):
        return sources.types()

    def source_schema(self):
        return sources.SCHEMA

    def save_config(self, cfg):
        seen = set()
        for i, l in enumerate(cfg.get("lists", [])):
            if not l.get("id") or l["id"] in seen:
                l["id"] = "list%d" % i
            seen.add(l["id"])
            l.setdefault("title", l["id"])
            l.setdefault("enabled", True)
            l.setdefault("items", [])
        cfg.setdefault("name", self.config.get("name", "fermo"))
        if not store.save(CONFIG_FILE, cfg):
            return False
        self.config = cfg
        self.good = {}
        self.views = []
        self.last_poll_ms = None
        self.dirty = True
        self.need_prime = True   # new content: resync
        print("main: config saved (%d lists)" % len(cfg.get("lists", [])))
        return True

    # ---------- sources ----------

    def ctx(self):
        lid = self.cur_list().get("id", "?")
        return {"now": net.now(),
                "clock_ok": net.ntp_ok(),
                "notifications": self.notifications,
                "wallpaper_idx": self.wallpaper_idx.get(lid, 0),
                "list_id": lid}

    def poll(self):
        l = self.cur_list()
        lid = l.get("id", "?")
        items = l.get("items", [])
        ctx = self.ctx()
        self.views = []
        for idx, item in enumerate(items):
            r = sources.fetch(item, ctx)
            key = (lid, idx)
            if r.get("err"):
                prev = self.good.get(key)
                if prev and time.time() - prev[1] < 1800:
                    v = dict(prev[0])
                    v["err"] = "data %s, offline" % sources.hhmm_of_ts(prev[1])
                    self.views.append(v)
                else:
                    self.views.append(r)
            else:
                self.good[key] = (r, time.time())
                self.views.append(r)
        self.last_poll_ms = time.ticks_ms()

    def _footer(self, hhmm):
        agg = self.last_refresh_hhmm or hhmm
        where = self.ip or self.config.get("name", "fermo")
        return "%s · upd %s" % (sources.fit(where, 14), agg)

    def _hash(self, hhmm):
        l = self.cur_list()
        # For wallpapers do not include the 12 KB of data in repr: just
        # the slot (changes on each rotation) is enough to detect image change.
        views_h = []
        for v in self.views:
            if v.get("wallpaper"):
                v2 = {k: val for k, val in v.items() if k != "wallpaper"}
                v2["wallpaper"] = "wp:%s" % v.get("wallpaper_slot", "?")
                views_h.append(v2)
            else:
                views_h.append(v)
        data = repr((l.get("id"), views_h, self._footer(hhmm)))
        return ubinascii.hexlify(uhashlib.sha256(data).digest()).decode()

    def render_and_display(self, hhmm, prime=False):
        l = self.cur_list()
        gc.collect()
        # Wallpaper views are rendered within the grid by draw_list
        # (they respect their span like any other widget).
        render.draw_list(self.epd.fb, self.epd.buffer, self.views,
                         self._footer(hhmm), hhmm)
        # Adaptive anti-ghosting: if too many pixels changed compared to
        # the last shown image, force prime (black pass) even if not
        # scheduled by prime_every counter. The "slow update" waveform
        # does not clear pixels well when the previous state is very
        # different (bar moving, text changing, adaptive layout
        # redistributing everything vertically).
        if not prime and self.prev_buf is not None:
            buf = self.epd.buffer
            prev = self.prev_buf
            diff = n = 0
            for i in range(0, len(buf), 2):   # sample 1 byte out of 2
                if buf[i] != prev[i]:
                    diff += 1
                n += 1
            thr = int(self.config.get("ghost_threshold", 15))
            if n and diff * 100 // n >= thr:
                prime = True
                print("main: forced prime (%d%% bytes changed, threshold %d%%)"
                      % (diff * 100 // n, thr))
        self.epd.display(prime=prime)
        # save current frame for comparison at next refresh
        if self.prev_buf is None:
            self.prev_buf = bytearray(len(self.epd.buffer))
        self.prev_buf[:] = self.epd.buffer
        self.refreshes += 1
        self.last_refresh_hhmm = hhmm or "--:--"

    # ---------- commands from web/push ----------

    def force_refresh(self):
        self.force = True
        self.need_prime = True

    def show(self, list_id):
        for i, l in enumerate(self.lists()):
            if l.get("id") == list_id or l.get("title") == list_id:
                self.cur = i
                self.last_switch_ms = time.ticks_ms()
                self.last_poll_ms = None
                self.force = True
                self.need_prime = True
                # Advance wallpaper if the list has one.
                # Default -1: first increment brings to 0 (first URL).
                lid = l.get("id", "?")
                self.wallpaper_idx[lid] = self.wallpaper_idx.get(lid, -1) + 1
                return True, "ok"
        return False, "list not found"

    def push(self, d):
        secret = self.config.get("push_secret", "")
        if secret and d.get("secret") != secret:
            return False, "invalid secret"
        n = {"title": sources.fit(d.get("title", ""), 40),
             "body": sources.fit(d.get("body", ""), 140),
             "ts": time.time()}
        self.notifications.insert(0, n)
        del self.notifications[NOTIF_MAX:]
        store.save(NOTIF_FILE, self.notifications)
        self.dirty = True
        self.need_prime = True
        print("main: push notification:", n["title"])
        return True, "ok"

    # ---------- status / frame for the UI ----------

    def status(self):
        l = self.cur_list()
        return {
            "version": VERSION,
            "name": self.config.get("name", "fermo"),
            "ip": self.ip,
            "ap_mode": self.ap_mode,
            "rssi": net.rssi(),
            "ntp": net.ntp_ok(),
            "uptime_s": time.ticks_diff(time.ticks_ms(), self.boot_ms) // 1000,
            "cur_list": l.get("id"),
            "cur_title": l.get("title"),
            "lists": [{"id": x.get("id"), "title": x.get("title"),
                       "enabled": bool(x.get("enabled", True))} for x in self.lists()],
            "notifications": len(self.notifications),
            "refreshes": self.refreshes,
            "last_refresh": self.last_refresh_hhmm,
            "heap": gc.mem_free(),
        }

    def frame_info(self):
        b64 = ubinascii.b2a_base64(bytes(self.epd.buffer)).decode().strip()
        return {"w": epd.EPD_3in7.WIDTH, "h": epd.EPD_3in7.HEIGHT,
                "list": self.cur_list().get("id"), "sha": self.last_hash or "",
                "b64": b64}

    # ---------- screens ----------

    def draw_setup_screen(self):
        views = [
            {"title": "", "big": "SETUP", "pct": "", "progress": None,
             "lines": ["no wifi.json: connect your", "phone to the AP and open the page"],
             "err": ""},
            {"title": "NETWORK", "big": net.AP_SSID, "pct": "", "progress": None,
             "lines": ["password: %s" % net.AP_PASS, "http://%s" % net.ip()],
             "err": ""},
        ]
        render.draw_list(self.epd.fb, self.epd.buffer, views, "wifi setup")
        self.epd.display(prime=True)

    # ---------- list rotation ----------

    def next_list(self):
        """Advance to the next enabled list. Called by timer or button."""
        ens = self.enabled_idx()
        if len(ens) <= 1:
            return
        for k in range(len(self.lists())):
            self.cur = (self.cur + 1) % len(self.lists())
            if self.cur in ens:
                break
        self.last_switch_ms = time.ticks_ms()
        self.last_poll_ms = None  # immediate poll of new list
        self.dirty = True          # and redraw with new list
        self.need_prime = True       # rotation: black pass anti-ghosting
        # Advance wallpaper of incoming list (URL rotation).
        # Default -1: first increment brings to 0 (first slot).
        new_lid = self.cur_list().get("id", "?")
        self.wallpaper_idx[new_lid] = self.wallpaper_idx.get(new_lid, -1) + 1

    # ---------- main loop ----------

    def step(self):
        if self.wdt:
            self.wdt.feed()
        if self.ap_mode:
            return
        # wifi reconnection if dropped
        if not net.is_connected():
            now = time.ticks_ms()
            if self.last_wifi_try_ms is None or time.ticks_diff(now, self.last_wifi_try_ms) > 15000:
                self.last_wifi_try_ms = now
                print("main: wifi lost, reconnecting..")
                _, ip = net.connect(10)
                if ip:
                    self.ip = ip
                    net.sync_time()
            return  # without network no polling (server stays active)
        net.maybe_resync()
        # poll sources of current list
        poll_int = int(self.config.get("poll_seconds", 20)) * 1000
        if self.last_poll_ms is None or time.ticks_diff(time.ticks_ms(), self.last_poll_ms) >= poll_int:
            self.poll()
            self.dirty = True
        # render if content changed
        hhmm = net.fmt_hhmm() if net.ntp_ok() else ""
        if self.dirty:
            h = self._hash(hhmm)
            if self.force or h != self.last_hash:
                prime = (self.refreshes == 0 or self.need_prime or
                         self.refreshes % int(self.config.get("prime_every", 8)) == 0)
                self.render_and_display(hhmm, prime=prime)
                self.need_prime = False
                self.last_hash = h
            self.dirty = False
            self.force = False
        # list rotation (timer) — skipped when rotation_paused is set.
        # The physical button still works when paused (manual override).
        if not self.config.get("rotation_paused", False):
            ens = self.enabled_idx()
            l = self.cur_list()
            dwell = int(l.get("dwell", self.config.get("rotate_seconds", 45))) * 1000
            if len(ens) > 1 and time.ticks_diff(time.ticks_ms(), self.last_switch_ms) >= dwell:
                self.next_list()

        # next-list button (D7 = GPIO44, active LOW with pull-up)
        if self.btn is not None:
            pressed = self.btn.value() == 0
            now_ms = time.ticks_ms()
            if pressed and not self.btn_prev and time.ticks_diff(now_ms, self.btn_last_ms) > 300:
                self.btn_last_ms = now_ms
                print("main: button pressed, next list")
                self.next_list()
            self.btn_prev = pressed


def run(duration_s=None, port=80):
    """Entry point (main.py at boot). duration_s only for REPL tests."""
    gc.collect()
    print("Fermo v%s on %s" % (VERSION, "XIAO ESP32-S3"))
    app = App()
    conf = net.get_wifi_conf()
    ip = None
    if conf:
        for attempt in range(2):
            _, ip = net.connect(20, conf)
            if ip:
                break
    if ip:
        app.ip = ip
        net.sync_time()
        sources.warm_dns(app.config)   # IP cached before DNS misbehaves
    else:
        app.ap_mode = True
        net.start_ap()
        app.draw_setup_screen()
    app.srv.start(port)
    if duration_s is None:
        # 300 s: wallpaper downloads (BMP ~1 MB via HTTPS) can block
        # the loop for 30-60 s; the watchdog is still fed during
        # download via the feed callback in httpclient.
        app.wdt = machine.WDT(timeout=300000)
        print("main: watchdog active (300 s)")
    t_end = time.ticks_add(time.ticks_ms(), duration_s * 1000) if duration_s else None
    import sys
    while True:
        try:
            app.step()
        except KeyboardInterrupt:
            # Ctrl-C from REPL (mpremote): exit loop to free the REPL.
            # Without this, except Exception would also catch
            # KeyboardInterrupt on some MicroPython ports and the REPL
            # would remain unreachable until physical reset.
            print("main: interrupted from keyboard, REPL free")
            return
        except Exception as e:
            # never die: an isolated error (network, EPD, json) must not
            # stop the loop and trigger the watchdog
            sys.print_exception(e)
            print("main: error in loop, continuing")
        if t_end is not None and time.ticks_diff(time.ticks_ms(), t_end) > 0:
            print("main: run(%ds) terminated" % duration_s)
            return
        time.sleep_ms(120)


if __name__ == "__main__":
    run()
