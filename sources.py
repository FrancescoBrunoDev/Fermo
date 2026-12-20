# Data sources of the framework ("source registry").
#
# Each item type declared in SCHEMA automatically appears in the web
# interface (the form is generated from the declared fields) and is queried
# by fetch() to produce a normalized "view" that the renderer draws:
#
#   {"title": str,            # small item title
#    "big": str|"",           # large value (scale 2+)
#    "pct": str|"",           # OPTIONAL: custom label for the bar.
#                             # If empty, the renderer computes % from progress.
#    "progress": float|None,  # 0..1 -> progress bar with % inside (XOR)
#    "lines": [str],          # detail rows
#    "err": str|""}           # error message (if unreachable)
#
# To add a new source just: 1) add the entry to SCHEMA,
# 2) implement _fetch_<type>(item, ctx). The rest is automatic.

import gc
import time

import net

OPENCODE_USAGE_URL = "https://opencode.ai/zen/go/v1/usage"

DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
          "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

SCHEMA = {
    "clock": {
        "label": "Clock",
        "fields": [],
        "default_span": 1,
    },
    "static": {
        "label": "Static text",
        "fields": [("text", "Text row", "str", ""),
                   ("big", "Large value (optional)", "str", "")],
        "default_span": 1,
    },
    "snapmaker": {
        "label": "3D Printer (SnapMaker U1 / Moonraker)",
        "fields": [("name", "Display name", "str", "U1"),
                   ("host", "IP or hostname", "str", "192.168.188.93"),
                   ("port", "Moonraker port", "int", 7125)],
        "default_span": 2,
    },
    "opencode": {
        "label": "OpenCode Go (remaining credits)",
        "fields": [("name", "Display name", "str", "Go"),
                   ("api_key", "API key (opencode.ai console)", "str", "")],
        "default_span": 1,
    },
    "notifications": {
        "label": "Push notifications received by the device",
        "fields": [("name", "Display name", "str", "Notifications"),
                   ("max", "Notifications shown", "int", 5)],
        "default_span": 2,
    },
    "wallpaper": {
        "label": "Wallpaper (image from flash, center-cropped to span)",
        "fields": [("name", "Display name", "str", "Wallpaper"),
                   ("slots", "Wallpaper slots (e.g. 0,1,2, empty=all)", "str", ""),
                   ("random", "Random slot each rotation", "bool", False),
                   ("change_seconds", "Min seconds between changes (0=on list rotation)", "int", 0)],
        "default_span": 1,
    },
}

# Common fields for all widgets: span (vertical zones occupied, 1-3).
# Wallpaper also accepts span=0 for fullscreen (bypasses the grid).
SPAN_FIELD = ("span", "Vertical span (1-3 zones, wallpaper: 0=fullscreen)", "int", 0)


# ---------- helpers ----------

_ACCENTS = {"à": "a'", "è": "e'", "é": "e'", "ì": "i'", "ò": "o'", "ù": "u'",
            "À": "A'", "È": "E'", "É": "E'", "Ì": "I'", "Ò": "O'", "Ù": "U'",
            "°": " ", "'": "'", "€": "EUR", "£": "GBP", "·": "-"}


def ascii_clean(s):
    """The framebuf font is ASCII: converts accents, drops the rest."""
    out = []
    for ch in str(s):
        if 32 <= ord(ch) < 127:
            out.append(ch)
        else:
            out.append(_ACCENTS.get(ch, "?"))
    return "".join(out)


def fit(s, n):
    s = ascii_clean(s)
    if len(s) > n:
        s = s[:max(0, n - 2)] + ".."
    return s


# ---------- view factory ----------
# All views have the same structure: these helpers avoid repeating
# defaults everywhere and guarantee that fields are always present.

def view(title="", big="", pct="", progress=None, lines=None, err="", **kw):
    """Create a normalized view with defaults already filled in.

    Extra fields (e.g. wallpaper) pass via **kw."""
    v = {"title": str(title), "big": str(big), "pct": str(pct),
         "progress": progress, "lines": list(lines) if lines else [],
         "err": str(err)}
    v.update(kw)
    return v


def error_view(title, msg, lines=None, **kw):
    """Create an error view with consistent format."""
    kw.setdefault("big", "")
    kw["err"] = fit(str(msg), 24)
    return view(title=title, lines=lines, **kw)


def fmt_dur(minutes):
    m = int(minutes)
    if m >= 60:
        return "%dh%02d" % (m // 60, m % 60)
    return "%d min" % m


def fmt_temp(cur, tgt):
    if tgt and abs(tgt - cur) > 1.5:
        return "%d/%dC" % (round(cur), round(tgt))
    return "%dC" % round(cur)


def hhmm_of_ts(ts):
    """Epoch UTC -> 'HH:MM' in local time (or '' if invalid)."""
    try:
        t = time.localtime(float(ts) + net.rome_offset_s())
        return "%02d:%02d" % (t[3], t[4])
    except Exception:
        return ""


def _find(obj, key):
    """Recursive search for a key in nested dicts."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _find(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, key)
            if r is not None:
                return r
    return None


# ---------- fetchers ----------

def _fetch_clock(item, ctx):
    t = ctx["now"]
    name = item.get("name", "Clock")
    if not ctx.get("clock_ok", True):
        return view(title=name, big="--:--",
                    lines=["time not synced"])
    return view(title=name, big="%02d:%02d" % (t[3], t[4]),
                lines=[ascii_clean(net.fmt_date(t))])


def _fetch_static(item, ctx):
    return view(big=ascii_clean(item.get("big", "")),
                lines=[fit(item.get("text", ""), 28)] if item.get("text") else [])


def _fetch_snapmaker(item, ctx):
    import httpclient
    host = item.get("host", "")
    port = int(item.get("port", 7125))
    name = item.get("name", "Printer")
    url = "http://%s:%d/printer/objects/query?print_stats&virtual_sdcard&display_status&extruder&heater_bed" % (host, port)
    try:
        status, data = httpclient.get_json(url, timeout=8)
    except MemoryError:
        gc.collect()
        raise
    if status != 200:
        raise OSError("HTTP %d" % status)
    st = data.get("result", {}).get("status", {})
    ps = st.get("print_stats", {})
    vsd = st.get("virtual_sdcard", {})
    dsp = st.get("display_status", {})
    ext = st.get("extruder", {})
    bed = st.get("heater_bed", {})

    state = ps.get("state", "standby")
    LABEL = {"printing": "PRINTING", "paused": "PAUSED",
             "complete": "COMPLETE", "standby": "READY",
             "error": "ERROR", "cancelled": "CANCELLED"}
    big = LABEL.get(state, state.upper())
    p = dsp.get("progress") or vsd.get("progress") or 0.0
    lines = []
    fn = ps.get("filename") or ""
    if fn:
        fn = fit(str(fn).rsplit(".gcode", 1)[0].rsplit(".gco", 1)[0], 28)
        lines.append(fn)
    info = ps.get("info") or {}
    pd = ps.get("print_duration") or 0
    if state == "printing":
        # The % is already in the progress bar: here only layer and ETA.
        parts = []
        if info.get("total_layer"):
            parts.append("layer %s/%s" % (info.get("current_layer", "?"),
                                          info.get("total_layer")))
        if 0.02 < p < 1.0 and pd > 30:
            parts.append("ETA %s" % fmt_dur(pd * (1 - p) / p / 60))
        if parts:
            lines.append(" · ".join(parts))
    elif state == "complete":
        if pd > 60:
            lines.append("duration %s" % fmt_dur(pd / 60))
    if ext.get("temperature") is not None:
        lines.append("nozzle %s · bed %s" % (
            fmt_temp(ext.get("temperature", 0), ext.get("target", 0)),
            fmt_temp(bed.get("temperature", 0), bed.get("target", 0))))
    # Note: pct is NOT set here — the renderer computes it
    # automatically from progress when drawing the bar (data-driven).
    return view(title=name, big=big,
                progress=p if state in ("printing", "paused") else None,
                lines=lines)


def _days_from_civil(y, mo, da):
    """Days since 1970-01-01 for a civil date (Hinnant's algorithm).
    Small numbers: the full epoch (1.8e9) does not fit in the ESP32
    small int and the device clock does not start from real 1970."""
    y2 = y - 1 if mo <= 2 else y
    m2 = mo + 9 if mo <= 2 else mo - 3      # March = month 0
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * m2 + 2) // 5 + da - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _reset_in(s):
    """Time until window reset: '45m', '3h', '12d' or '?'.

    The device epoch (time.time()) has a non-standard base: it cannot
    be compared with a real 1970 epoch. Calendar days are compared
    instead, small and independent of the base."""
    try:
        d, rest = str(s).split("T")
        y, mo, da = [int(x) for x in d.split("-")]
        h = int(rest[:2])
        mi = int(rest[3:5])
        days = _days_from_civil(y, mo, da)
        secs = h * 3600 + mi * 60
        t = time.localtime(time.time())    # UTC as the device understands it
        nd = _days_from_civil(t[0], t[1], t[2])
        ns = t[3] * 3600 + t[4] * 60 + t[5]
        dt = (days - nd) * 86400 + (secs - ns)
        if dt < 60:
            return "1m"
        if dt < 5400:
            return "%dm" % (dt // 60)
        if dt < 172800:
            return "%dh" % (dt // 3600)
        return "%dd" % (dt // 86400)
    except Exception:
        return "?"


def _fetch_opencode(item, ctx):
    import httpclient
    import time as _time
    name = item.get("name", "Go")
    lines = []
    progress = None
    err = ""
    key = item.get("api_key", "")
    if key:
        try:
            status, data = httpclient.get_json(
                OPENCODE_USAGE_URL,
                headers={"Authorization": "Bearer " + key}, timeout=12)
            if status != 200:
                raise OSError("HTTP %d" % status)
            usage = _find(data, "usage") or data
            windows = []
            for w in ("rolling", "weekly", "monthly"):
                d = _find(usage, w)
                if isinstance(d, dict):
                    windows.append((w, d))
            if not windows:
                raise ValueError("no usage window")
            # for each window: % remaining and when it resets
            LABEL = {"rolling": "5h", "weekly": "week", "monthly": "month"}
            rems = []
            for w, d in windows:
                pct = d.get("percent")
                r = (100 - round(min(100.0, max(0.0, pct)))
                     if isinstance(pct, (int, float)) else None)
                rems.append(r)
                lbl = LABEL.get(w, w[:4])
                if d.get("status") not in (None, "ok"):
                    lbl += "!"      # window at limit
                lbl += " " * (5 - len(lbl))
                rs = ("%3d%%" % r) if r is not None else "  ? "
                lines.append(lbl + rs + "  reset " + _reset_in(d.get("resetsAt")))
            ok = [r for r in rems if r is not None]
            if ok:
                worst = min(ok)      # the most consumed window commands
                # No big: the % is already in the bar (progress), avoid
                # the redundancy "REMAINING X%" + bar "(100-X)%".
                # bar = consumption: if 9% remains the bar is 91% full
                progress = (100 - worst) / 100.0
            else:
                progress = None
        except MemoryError:
            gc.collect()
            raise
        except Exception as e:
            err = "usage: " + fit(str(e), 20)
    else:
        err = "api key missing"
    return view(title=name, progress=progress, lines=lines, err=err)


def _notif_lines(items, max_n, ctx):
    lines = []
    for n in items[:max_n]:
        hm = hhmm_of_ts(n.get("ts", 0))
        body = fit(n.get("body", ""), 26)
        title = fit(n.get("title", ""), 26)
        head = ("[%s] " % hm) if hm else ""
        lines.append(head + title)
        if body and len(lines) < max_n * 2:
            lines.append("  " + body)
    return lines


def _fetch_notifications(item, ctx):
    name = item.get("name", "Notifications")
    items = ctx.get("notifications", [])
    big = "%d received" % len(items) if items else "No notifications"
    return view(title=name, big=big,
                lines=_notif_lines(items, int(item.get("max", 5)) * 2, ctx))


# Module-level state for wallpaper change throttling.
# Maps list_id -> (last_change_timestamp, current_slot)
_wp_state = {}


def _fetch_wallpaper(item, ctx):
    """Read a raw 1-bit wallpaper from flash and return it fullscreen.

    Wallpapers are BMP files uploaded by the user via the endpoint
    POST /api/wallpaper (which decodes them and saves as raw 1-bit in
    /wp/slot_N.bin). Here we only read raw bytes from flash: zero
    download, zero decoding, zero loop blocks.

    If the item has multiple slots (e.g. "0,1,2"), rotates using the
    index in ctx['wallpaper_idx'] (incremented by main.py on each rotation).
    If 'random' is true, picks a random slot. The 'change_seconds' field
    throttles how often the slot can change: 0 means change on every
    list rotation, >0 means at most once every N seconds.
    """
    import wallpaper
    name = item.get("name", "Wallpaper")
    raw = str(item.get("slots", "0"))
    slots = []
    for s in raw.replace(" ", "").split(","):
        try:
            slots.append(int(s))
        except ValueError:
            pass
    if not slots:
        # Empty slots field: use all available slots from flash
        slots = wallpaper.list_slots()
        if not slots:
            slots = [0]

    if item.get("random"):
        # Random mode with optional time-based throttling.
        # change_seconds=0: pick a new random slot on every fetch
        # change_seconds>0: keep current slot until N seconds have passed
        import random
        change_sec = int(item.get("change_seconds", 0) or 0)
        lid = ctx.get("list_id", "?")
        now = time.time()
        last_time, cur_slot = _wp_state.get(lid, (0, -1))

        if change_sec > 0 and cur_slot >= 0 and (now - last_time) < change_sec:
            # Not enough time passed: keep current slot
            slot = cur_slot if cur_slot in slots else slots[0]
        else:
            # Time to change: pick a new random slot
            slot = slots[random.getrandbits(8) % len(slots)]
            _wp_state[lid] = (now, slot)
    else:
        # Sequential mode: rotate through slots using wallpaper_idx
        # (incremented by main.py on each list rotation)
        idx = ctx.get("wallpaper_idx", 0) % len(slots)
        slot = slots[idx]

    data = wallpaper.load_slot(slot)
    if data is None:
        available = wallpaper.list_slots()
        msg = "slot %d empty" % slot
        if available:
            msg += " (present: %s)" % ",".join(str(s) for s in available)
        return error_view(name, "wallpaper missing", lines=[fit(msg, 28)])

    return view(title=name, wallpaper=data, wallpaper_slot=slot)


_FETCHERS = {
    "clock": _fetch_clock,
    "static": _fetch_static,
    "snapmaker": _fetch_snapmaker,
    "opencode": _fetch_opencode,
    "notifications": _fetch_notifications,
    "wallpaper": _fetch_wallpaper,
}


def types():
    return list(SCHEMA.keys())


def default_span(type_name):
    """Default span for a widget type (1-3 vertical zones)."""
    return SCHEMA.get(type_name, {}).get("default_span", 1)


def fetch(item, ctx):
    """Query the source of an item. Returns the view (with 'err' if failed).

    Automatically adds the "span" field from the item config
    (or the type default) for the renderer zone layout."""
    t = item.get("type")
    fn = _FETCHERS.get(t)
    # Span: from item config, otherwise type default
    span = item.get("span")
    if span is None:
        span = default_span(t)
    try:
        span = int(span)
        # span=0 means fullscreen (wallpaper only): bypasses the grid
        if not (t == "wallpaper" and span == 0):
            span = max(1, min(3, span))
    except (ValueError, TypeError):
        span = default_span(t)

    if fn is None:
        v = error_view(t or "?", "unknown type", big="?")
    else:
        try:
            v = fn(item, ctx)
        except Exception as e:
            v = error_view(item.get("name", t),
                           str(e) or type(e).__name__)
    v["span"] = span
    return v


def warm_dns(cfg):
    """Pre-resolve source hosts at boot (see httpclient.warm).

    To be called as soon as wifi is up: if later the router DNS
    stops responding for a name, the device already has the IP cached."""
    import httpclient
    try:
        httpclient.warm({OPENCODE_USAGE_URL.split("/")[2]})
    except Exception:
        pass
