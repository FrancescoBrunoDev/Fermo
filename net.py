# WiFi, configuration access point, NTP time with Europe/Rome timezone.
#
# wifi.json (created by setup AP or manually):
#   {"ssid": "MyNetwork", "pass": "secret"}

import network
import time
import store

WIFI_FILE = "wifi.json"
AP_SSID = "fermo-setup"
AP_PASS = "fermo-setup"

_ntp_ok = False
_ntp_last_try = 0


# ---------- WiFi station ----------

def get_wifi_conf():
    w = store.load(WIFI_FILE)
    if isinstance(w, dict) and w.get("ssid"):
        return w
    return None


def sta():
    return network.WLAN(network.STA_IF)


def connect(timeout_s=20, conf=None):
    """Connect to the network from wifi.json. Returns (sta, ip) or (None, None)."""
    conf = conf or get_wifi_conf()
    if not conf:
        return None, None
    s = sta()
    s.active(True)
    try:
        s.config(dhcp_hostname=conf.get("hostname", "fermo"))
    except Exception:
        pass
    if s.isconnected():
        return s, s.ifconfig()[0]
    print("net: connecting to", conf["ssid"])
    s.connect(conf["ssid"], conf.get("pass", ""))
    t0 = time.ticks_ms()
    while not s.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_s * 1000:
            print("net: connection timeout")
            return None, None
        time.sleep_ms(200)
    ip = s.ifconfig()[0]
    print("net: connected", ip, "rssi", rssi())
    return s, ip


def rssi():
    try:
        return sta().status("rssi")
    except Exception:
        return 0


def ip():
    try:
        s = sta()
        if s.isconnected():
            return s.ifconfig()[0]
    except Exception:
        pass
    try:
        return network.WLAN(network.AP_IF).ifconfig()[0]
    except Exception:
        return ""


def is_connected():
    try:
        return sta().isconnected()
    except Exception:
        return False


# ---------- Configuration access point ----------

def start_ap():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    try:
        ap.config(essid=AP_SSID, password=AP_PASS)
    except Exception:
        ap.config(essid=AP_SSID)
    print("net: AP active '%s' pass '%s' on %s" % (AP_SSID, AP_PASS, ap.ifconfig()[0]))
    return ap


# ---------- Time: SNTP + Europe/Rome timezone (EU DST) ----------

def _zeller(y, m, d):
    # h: 0=Saturday, 1=Sunday, ... 6=Friday
    if m < 3:
        m += 12
        y -= 1
    k = y % 100
    j = y // 100
    return (d + (13 * (m + 1)) // 5 + k + k // 4 + j // 4 + 5 * j) % 7


def _last_sunday(year, month):
    return 31 - ((_zeller(year, month, 31) + 1) % 7)


def rome_offset_s():
    """+3600 winter, +7200 daylight saving (last Sunday of March 01:00 UTC
    -> last Sunday of October 01:00 UTC)."""
    t = time.gmtime()
    start = (3, _last_sunday(t[0], 3), 1)
    end = (10, _last_sunday(t[0], 10), 1)
    now = (t[1], t[2], t[3])
    if start <= now < end:
        return 7200
    return 3600


def sync_time(retries=2):
    """SNTP: set the clock (UTC). Returns True if synced."""
    global _ntp_ok, _ntp_last_try
    _ntp_last_try = time.time()
    try:
        import ntptime
        for i in range(retries):
            try:
                ntptime.settime()
                _ntp_ok = True
                print("net: time synced (UTC)")
                return True
            except Exception as e:
                print("net: ntp retry:", e)
                time.sleep(1)
    except ImportError:
        pass
    _ntp_ok = False
    return False


def ntp_ok():
    return _ntp_ok


def maybe_resync(interval_s=6 * 3600):
    global _ntp_last_try
    if _ntp_ok and time.time() - _ntp_last_try > interval_s:
        sync_time()


def now():
    """time.localtime() in local time (Europe/Rome)."""
    return time.localtime(time.time() + rome_offset_s())


def fmt_hhmm(t=None):
    t = t or now()
    return "%02d:%02d" % (t[3], t[4])


def fmt_date(t=None):
    t = t or now()
    DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
    MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    return "%s %d %s %d" % (DAYS[t[6]], t[2], MONTHS[t[1] - 1], t[0])
