# Renderer: turns a list of "views" (see sources.py) into pixels on the
# 240x416 framebuffer (bit 1 = black), reusing text_scaled from epd.py.
#
# WIDGET layout on a vertical grid of 3 ZONES.
# The content area is divided into 3 equal zones; each widget occupies
# 1-3 zones ("span" field of the view, default per type in sources.py).
# E.g.: printer span=2 + opencode span=1 = full screen.
# Each widget adapts its content TO THE HEIGHT OF ITS ZONE
# (big scale, bar height, line-height, padding are computed per
# widget, not global). Wallpaper views are blitted within their zone
# with vertical center-crop.
#
#   +--------------------------------+
#   |           12:34                |  header: centered clock scale 2
#   +--------------------------------+
#   |  Zone 1                        |  \
#   |  [widget span=2..........]     |   } widget 1 (2 zones)
#   |  Zone 2                        |  /
#   +--------------------------------+
#   |  Zone 3                        |  widget 2 (1 zone)
#   |  [widget span=1.......]        |
#   +--------------------------------+
#   | upd 12:34 · fermo 192.168.1.5   |  footer
#   +--------------------------------+
#
# Within each zone the layout is adaptive: taller bars,
# airier rows, bigger big scale if there is room.

import framebuf
from epd import text_scaled
import sources

W, H = 240, 416
M = 10                    # side margin
WIDTH_PX = W - 2 * M      # 220 px usable width

# --- built-in 8x8 font metrics ---
LH = {1: 10, 2: 18, 3: 26, 4: 34}   # line-height per scale (8px font * scale + 2)
LH1_MAX = 22              # max line-height for detail rows (expanded)

# --- header ---
Y_HEADER_TEXT = 8
Y_HEADER_END = 30         # line below header

# --- footer ---
Y_FOOTER_LINE = 392
Y_FOOTER_TEXT = 398

# --- content area ---
Y_CONTENT_START = Y_HEADER_END + 6    # 36
Y_CONTENT_END = Y_FOOTER_LINE - 4     # 388
CONTENT_H = Y_CONTENT_END - Y_CONTENT_START  # 352

# --- vertical zone grid ---
N_ZONES = 3                   # screen divided into 3 vertical zones
ZONE_H = CONTENT_H // N_ZONES  # ~117 px per zone

# --- adaptive parameters (min = compact, max = expanded) ---
BAR_H_MIN, BAR_H_MAX = 12, 48   # progress bar height
GAP_MIN, GAP_MAX = 10, 48       # gap between items (includes separator)
PAD_MAX = 30                    # max internal padding per item (around big/bar)
PCT_CHARS = 5                   # max width of pct field

# --- compact mode caps (when multiple widgets share the screen) ---
# When 2+ widgets are on screen, expansion is moderated (not eliminated)
# to keep sizing consistent across widgets. Combined with vertical
# centering in draw_item, this gives balanced, pleasant layouts.
BAR_H_MAX_COMPACT = 32          # was 48 full / 24 too tight
PAD_MAX_COMPACT = 18            # was 30 full / 12 too tight
LH1_MAX_COMPACT = 16            # was 22 full / 14 too tight
BIG_SCALE_MAX_COMPACT = 2       # no big expansion: consistency


def _text(fb, s, x, y, scale=1):
    text_scaled(fb, s, x, y, scale)


def _bold(fb, s, x, y, scale=1):
    text_scaled(fb, s, x, y, scale)
    text_scaled(fb, s, x + 1, y, scale)


def _text_right(fb, s, y, scale=1, bold=False):
    """Right-aligned text (margin M). Avoids repeating
    W - M - len(s) * 8 * scale everywhere."""
    x = W - M - len(s) * 8 * scale
    ( _bold if bold else _text)(fb, s, x, y, scale)


def _text_xor(fb, s, x, y, scale=1):
    """Draw text in XOR: where the glyph is active, invert the pixel.

    On black background (1) the pixel becomes white (0), on white (0) it
    becomes black (1): automatic "inverse video" effect on the underlying
    background."""
    w = len(s) * 8
    tmp = framebuf.FrameBuffer(bytearray(w + 8), w, 8, framebuf.MONO_HMSB)
    tmp.text(s, 0, 0, 1)
    for yy in range(8):
        for xx in range(w):
            if tmp.pixel(xx, yy):
                if scale == 1:
                    fx, fy = x + xx, y + yy
                    fb.pixel(fx, fy, fb.pixel(fx, fy) ^ 1)
                else:
                    for dy in range(scale):
                        fy = y + yy * scale + dy
                        for dx in range(scale):
                            fx = x + xx * scale + dx
                            fb.pixel(fx, fy, fb.pixel(fx, fy) ^ 1)


def progress_bar(fb, x, y, w, h, p, label=""):
    """Horizontal bar with centered label with inversion (XOR).

    The label is drawn in XOR: on the filled (black) part it appears
    white, on the empty (white) part it appears black."""
    fb.rect(x, y, w, h, 1)
    if p:
        fw = int((w - 4) * max(0.0, min(1.0, p)))
        if fw > 0:
            fb.fill_rect(x + 2, y + 2, fw, h - 4, 1)
    if label:
        scale = 2 if h >= 20 else 1
        tw = len(label) * 8 * scale
        th = 8 * scale
        lx = x + 2 + max(0, (w - 4 - tw) // 2)
        ly = y + 2 + max(0, (h - 4 - th) // 2)
        _text_xor(fb, label, lx, ly, scale)


def _pct_in_bar(v):
    """True if the percentage should be drawn INSIDE the progress bar.

    Now it is ALWAYS True when there is a bar: the % is computed from the
    progress value (or from explicit pct if the source provides it).
    No hard-coded logic per source."""
    return v.get("progress") is not None


def _bar_label(v):
    """Label to show inside the progress bar.

    Uses explicit pct if the source provides it, otherwise computes
    the percentage from the progress value (0.42 -> '42%')."""
    pct = sources.ascii_clean(str(v.get("pct") or "")).strip()
    if pct:
        return pct[:PCT_CHARS]
    p = v.get("progress")
    if p is not None:
        return "%d%%" % round(max(0.0, min(1.0, float(p))) * 100)
    return ""


def _has_big_row(v):
    """True if the item takes a row for the big (or for pct outside bar)."""
    return bool(v.get("big")) or (bool(v.get("pct")) and not _pct_in_bar(v))


def _big_max_scale(v, max_scale):
    """The highest scale (<= max_scale) at which big fits in width.

    The pct does not take width on the big row: if there is a bar it goes
    inside it, otherwise it goes on the title row (scale >= 3) or side by
    side (scale 2, but in that case big has already been truncated for width).
    """
    big = str(v.get("big") or "")
    if not big:
        return max_scale     # no big: does not limit scale
    for s in range(max_scale, 2, -1):
        if len(big) * 8 * s <= WIDTH_PX:
            return s
    return 2


def _item_height(v, p):
    """Height of an item with parameters p (final gap excluded).

    p = dict(big_scale, title_scale, bar_h, line_h, pad)"""
    h = 0
    pad3 = p["pad"] // 3
    if v.get("title"):
        h += LH[p["title_scale"]] + pad3
    if _has_big_row(v):
        h += LH[p["big_scale"]] + pad3
    if v.get("progress") is not None:
        h += p["bar_h"] + 6 + pad3
    h += p["line_h"] * len(v.get("lines") or [])
    if v.get("err"):
        h += p["line_h"]
    return h


def _layout_item(v, alloc_h, compact=False):
    """Adaptive parameters for ONE widget in its allocated height.

    Like the old global _layout but for a single widget: finds the best
    big_scale/bar_h/line_h/pad that fits in alloc_h pixels.
    Returns (params, content_h) where content_h is the actual height
    occupied (<= alloc_h).

    When compact=True (multiple widgets on screen), expansion is capped
    to keep sizing consistent across widgets: uniform title scale, no big
    scale expansion, shorter bars, tighter padding."""
    p = {"big_scale": 2, "title_scale": 1,
         "bar_h": BAR_H_MIN, "line_h": LH[1], "pad": 0}

    # Select caps based on mode
    bar_max = BAR_H_MAX_COMPACT if compact else BAR_H_MAX
    pad_max = PAD_MAX_COMPACT if compact else PAD_MAX
    lh_max = LH1_MAX_COMPACT if compact else LH1_MAX

    natural = _item_height(v, p)
    if natural >= alloc_h:
        return p, natural  # compact: might overflow, caller truncates

    extra = alloc_h - natural

    # 1. taller bar
    if v.get("progress") is not None and extra > 0:
        add = min(bar_max - BAR_H_MIN, extra)
        p["bar_h"] += add
        extra -= add

    # 2. airier rows
    n_lines = len(v.get("lines") or []) + bool(v.get("err"))
    if n_lines and extra > 0:
        add = min(lh_max - LH[1], extra // n_lines)
        p["line_h"] += add
        extra -= add * n_lines

    # 3. internal padding (around title/big/bar)
    n_pads = (1 if v.get("title") else 0) + \
             (1 if _has_big_row(v) else 0) + \
             (1 if v.get("progress") is not None else 0)
    if n_pads and extra > 0:
        add = min(pad_max, (extra * 3) // n_pads)
        if add > 0:
            p["pad"] = add
            extra -= (add // 3) * n_pads

    # 4. big at larger scale if it fits in width and height
    if _has_big_row(v) and extra > 0 and not compact:
        big = str(v.get("big") or "")
        max_s = 4 if len(big) <= 6 else 3
        target = _big_max_scale(v, max_s)
        while target > p["big_scale"]:
            need = LH[target] - LH[p["big_scale"]]
            if extra >= need:
                p["big_scale"] = target
                extra -= need
                break
            target -= 1

    # 5. title at scale 2 if there is room (skip in compact mode:
    #    titles must stay uniform across widgets)
    if v.get("title") and not compact and extra >= LH[2] - LH[1]:
        p["title_scale"] = 2
        extra -= LH[2] - LH[1]

    return p, _item_height(v, p)


def draw_item(fb, buf, y, v, p, alloc_h, more_below=False):
    """Draw a widget vertically centered in its allocated space.

    Content is centered within the alloc_h pixels: extra space is split
    evenly above and below. The widget ALWAYS occupies its full span.
    Returns y + alloc_h.

    Wallpaper views (with "wallpaper" key) are blitted from the raw
    buffer with vertical center-crop to fit the allocated height."""
    # Wallpaper: blit raw 1-bit data with vertical center-crop
    if v.get("wallpaper"):
        wp_data = v["wallpaper"]
        max_y = y + alloc_h
        WP_ROWS = 416           # wallpaper source height
        LPB = 30                # 240/8 = 30 bytes per row
        rows_needed = min(alloc_h, WP_ROWS)
        start_row = (WP_ROWS - rows_needed) // 2  # center-crop
        for row in range(rows_needed):
            src = (start_row + row) * LPB
            dst = (y + row) * LPB
            buf[dst:dst + LPB] = wp_data[src:src + LPB]
        if more_below:
            fb.hline(M, max_y - 2, W - 2 * M, 1)
        return max_y

    lines = [sources.ascii_clean(str(x))[:28] for x in (v.get("lines") or [])]
    big = sources.ascii_clean(str(v.get("big") or ""))
    pct = sources.ascii_clean(str(v.get("pct") or ""))[:PCT_CHARS]
    err = sources.ascii_clean(str(v.get("err") or ""))
    bs = p["big_scale"]
    ts = p["title_scale"]
    pad3 = p["pad"] // 3

    # limit big for width at the chosen scale
    big = big[:max(1, WIDTH_PX // (8 * bs))]

    # Truncate rows that do not fit in the allocated height
    content_h = _item_height(v, p)
    max_y = y + alloc_h
    if content_h > alloc_h:
        # forced compact mode: reduce line_h to fit everything
        overflow = content_h - alloc_h
        n_lines = len(lines) + bool(err)
        if n_lines > 0:
            p = dict(p)
            p["line_h"] = max(8, p["line_h"] - overflow // n_lines - 1)
            content_h = _item_height(v, p)

    # Vertical centering: split extra space above and below content
    top_offset = max(0, (alloc_h - content_h) // 2)
    y += top_offset

    # The pct goes INSIDE the bar if there is progress; otherwise it sits
    # next to big (scale 2) or on the title row (scale >= 3).
    pct_in_bar = _pct_in_bar(v)
    pct_on_title = (bs >= 3 and pct and not pct_in_bar)

    if v.get("title") and y < max_y:
        t = sources.ascii_clean(str(v["title"])).upper()[:26 if ts == 1 else 12]
        _text(fb, t, M, y, ts)
        if pct_on_title:
            _text_right(fb, pct, y, scale=2, bold=True)
        y += LH[ts] + pad3
    elif pct_on_title and y < max_y:
        _text_right(fb, pct, y, scale=2, bold=True)
        y += LH[2] + pad3

    if _has_big_row(v) and y < max_y:
        if big:
            _bold(fb, big, M, y, bs)
        if pct and not pct_in_bar and not pct_on_title:
            _text_right(fb, pct, y, scale=bs, bold=True)
        y += LH[bs] + pad3

    if v.get("progress") is not None and y < max_y:
        label = _bar_label(v)
        progress_bar(fb, M, y + 2, W - 2 * M, p["bar_h"], v["progress"], label)
        y += p["bar_h"] + 6 + pad3

    for ln in lines:
        if y >= max_y:
            break
        _text(fb, ln, M, y)
        y += p["line_h"]
    if err and y < max_y:
        _text(fb, "! " + err[:26], M, y)
        y += p["line_h"]

    # Separator at the bottom boundary of this widget's zone
    if more_below:
        fb.hline(M, max_y - 2, W - 2 * M, 1)

    # The widget ALWAYS occupies its full span
    return max_y


def draw_footer(fb, text):
    fb.hline(M, Y_FOOTER_LINE, W - 2 * M, 1)
    _text(fb, str(text)[:28], M, Y_FOOTER_TEXT)


def _draw_header(fb, hhmm=""):
    """Draw the header: centered clock only, line below."""
    s_time = hhmm[:5] if hhmm else ""
    if s_time:
        w = len(s_time) * 8 * 2          # scale 2: 16px per character
        x = (W - w) // 2                  # horizontally centered
        _bold(fb, s_time, x, Y_HEADER_TEXT, 2)
    fb.hline(M, Y_HEADER_END, W - 2 * M, 1)


def draw_list(fb, buf, views, footer, hhmm=""):
    """Draw the screen with widget layout on a 3-zone grid.

    Each view has a "span" field (1-3): how many vertical zones it occupies.
    Widgets are placed sequentially from the top; if the total span
    exceeds 3 the excess zones are truncated.
    Wallpaper views are blitted within their zone (center-crop).
    Wallpaper with span=0 is fullscreen: bypasses the entire grid
    (no header, no footer, no border)."""
    # Fullscreen wallpaper: blit entire buffer and return immediately
    for v in views:
        if v.get("span") == 0 and v.get("wallpaper"):
            buf[:] = v["wallpaper"]
            return

    fb.fill(0)

    _draw_header(fb, hhmm)

    if not views:
        fb.rect(1, 1, W - 2, H - 2, 1)
        draw_footer(fb, footer)
        return

    y = Y_CONTENT_START
    zone_used = 0
    compact = len(views) > 1  # multiple widgets: cap expansion for consistency

    for i, v in enumerate(views):
        span = v.get("span", 1)
        try:
            span = max(1, min(N_ZONES, int(span)))
        except (ValueError, TypeError):
            span = 1

        # If span exceeds remaining zones, truncate
        if zone_used + span > N_ZONES:
            _text(fb, "..%d more widgets.." % (len(views) - i), M, y)
            break

        alloc_h = span * ZONE_H
        # Last zone: extend to Y_CONTENT_END to use all space
        if zone_used + span == N_ZONES:
            alloc_h = Y_CONTENT_END - y

        p, _ = _layout_item(v, alloc_h, compact=compact)
        more = (i < len(views) - 1) and (zone_used + span < N_ZONES)
        y = draw_item(fb, buf, y, v, p, alloc_h, more_below=more)
        zone_used += span

    # Redraw border on top (wallpaper blits may have covered it)
    fb.rect(1, 1, W - 2, H - 2, 1)
    draw_footer(fb, footer)
