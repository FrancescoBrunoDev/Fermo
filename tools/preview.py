#!/usr/bin/env python3
"""Render the display buffer (base64) as ASCII art and PNG.

Input: the base64 printed by selftest.py (with or without B64BEGIN/END
markers), from file or stdin. Usage:
    .venv/bin/mpremote connect /dev/ttyACM1 exec "import selftest; selftest.run()" \
        | .venv/bin/python3 tools/preview.py - -o /tmp/frame.png
"""

import argparse
import base64
import struct
import sys
import zlib

W, H = 240, 416
LB = W // 8  # 30 bytes per row (MONO_HMSB, bit 1 = black)


def parse_b64(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if "B64BEGIN" in lines:
        i1 = lines.index("B64BEGIN")
        i2 = lines.index("B64END") if "B64END" in lines else len(lines)
        lines = lines[i1 + 1:i2]
    raw = "".join(lines)
    return base64.b64decode(raw)


def ascii_art(buf, cw=3, ch=4):
    rows = []
    for cy in range(0, H, ch):
        row = []
        for cx in range(0, W, cw):
            n = tot = 0
            for y in range(cy, min(cy + ch, H)):
                for x in range(cx, min(cx + cw, W)):
                    on = (buf[y * LB + x // 8] >> (7 - x % 8)) & 1
                    n += on
                    tot += 1
            f = n / tot if tot else 0
            row.append("#" if f > 0.5 else ("+" if f > 0.15 else "."))
        rows.append("".join(row))
    return "\n".join(rows)


def write_png(buf, path):
    raw = bytearray()
    for y in range(H):
        raw.append(0)
        line = buf[y * LB:(y + 1) * LB]
        bits = []
        for byte in line:
            for j in range(8):
                bits.append((byte >> j) & 1)  # LSB: pixel x = bit x%8
        for on in bits:
            raw += bytes([16, 16, 16] if on else [246, 244, 236])
    out = bytearray(b"\x89PNG\r\n\x1a\n")

    def chunk(t, d):
        out.extend(struct.pack(">I", len(d)))
        out.extend(t)
        out.extend(d)
        out.extend(struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
    chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(bytes(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?", default="-",
                    help="file with base64 (default: stdin)")
    ap.add_argument("-o", "--png", default=None, help="also write a PNG")
    args = ap.parse_args()
    data = sys.stdin.read() if args.input == "-" else open(args.input).read()
    buf = parse_b64(data)
    if len(buf) != W * H // 8:
        print("WARNING: buffer of %d bytes (expected %d)" % (len(buf), W * H // 8),
              file=sys.stderr)
    print(ascii_art(buf))
    if args.png:
        write_png(buf, args.png)
        print("\nPNG written: %s" % args.png, file=sys.stderr)


if __name__ == "__main__":
    main()
