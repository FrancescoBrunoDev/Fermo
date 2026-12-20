# BMP decoder -> 1-bit framebuffer for 240x416 e-paper.
#
# Used during wallpaper upload (endpoint POST /api/wallpaper):
# the uploaded BMP file is decoded once and saved to flash
# as raw 1-bit (12480 bytes MONO_HMSB). During normal operation
# the device only reads raw bytes from flash: zero decoding, zero download.
#
# Supports uncompressed 24-bit (BGR) and 1-bit BMPs. For 24-bit applies
# grayscale conversion + Floyd-Steinberg dithering. For 1-bit
# extracts bits with nearest-neighbor scaling.
#
# readme.club images are 480x800 24-bit BMPs (~1.15 MB): they are
# resized to 240x416 with nearest-neighbor scaling and dithering.

W, H = 240, 416
RAW_SIZE = W * H // 8   # 12480 bytes


def _int32_le(b):
    """Read a signed little-endian int32 (MicroPython: int.from_bytes
    does not support signed=True, we do it manually)."""
    v = int.from_bytes(b, "little")
    if v >= 0x80000000:
        v -= 0x100000000
    return v


def decode_bmp(data, target_w=W, target_h=H):
    """Decode an in-memory BMP -> 1-bit MONO_HMSB bytearray.

    Returns a bytearray of target_w * target_h // 8 bytes, ready to be
    copied into epd.buffer or saved to flash.
    Raises ValueError if the format is not supported."""
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("not a BMP")

    data_offset = int.from_bytes(data[10:14], "little")
    width = _int32_le(data[18:22])
    height = _int32_le(data[22:26])
    bpp = int.from_bytes(data[28:30], "little")
    compression = int.from_bytes(data[30:34], "little")

    top_down = height < 0
    width = abs(width)
    height = abs(height)

    if compression != 0:
        raise ValueError("compressed BMP not supported")
    if width <= 0 or height <= 0:
        raise ValueError("invalid dimensions")
    if bpp == 24:
        return _decode_24(data, data_offset, width, height, top_down,
                          target_w, target_h)
    if bpp == 1:
        return _decode_1bit(data, data_offset, width, height, top_down,
                            target_w, target_h)
    raise ValueError("only 24-bit and 1-bit BMPs supported (bpp=%d)" % bpp)


def _decode_24(data, offset, src_w, src_h, top_down, dst_w, dst_h):
    """24-bit BGR BMP -> grayscale -> Floyd-Steinberg -> 1-bit."""
    row_size = ((src_w * 3 + 3) // 4) * 4   # rows aligned to 4 bytes
    out = bytearray(dst_w * dst_h // 8)

    # Floyd-Steinberg error buffer (indices 0..dst_w-1)
    err_cur = [0] * dst_w
    err_next = [0] * dst_w

    for dy in range(dst_h):
        sy = dy * src_h // dst_h
        src_row = sy if top_down else (src_h - 1 - sy)
        row_start = offset + src_row * row_size

        for i in range(dst_w):
            err_next[i] = 0

        for dx in range(dst_w):
            sx = dx * src_w // dst_w
            px = row_start + sx * 3
            if px + 2 >= len(data):
                break
            b = data[px]
            g = data[px + 1]
            r = data[px + 2]
            # Grayscale (approximated integer formula ITU-R BT.601)
            gray = (r * 77 + g * 150 + b * 29) >> 8

            old = gray + err_cur[dx]
            new = 255 if old >= 128 else 0
            err = old - new

            # bit 1 = black: new=0 (black) -> bit 1; new=255 (white) -> bit 0
            if new == 0:
                byte_idx = (dy * dst_w + dx) >> 3
                out[byte_idx] |= 1 << (7 - (dx & 7))

            # Floyd-Steinberg error diffusion
            if dx + 1 < dst_w:
                err_cur[dx + 1] += (err * 7) >> 4
            if dx > 0:
                err_next[dx - 1] += (err * 3) >> 4
            err_next[dx] += (err * 5) >> 4
            if dx + 1 < dst_w:
                err_next[dx + 1] += err >> 4

        err_cur, err_next = err_next, err_cur

    return out


def _decode_1bit(data, offset, src_w, src_h, top_down, dst_w, dst_h):
    """1-bit BMP -> bit extraction with nearest-neighbor scaling.

    In 1-bit BMP the palette is in the header: index 0 = palette[0] color,
    index 1 = palette[1]. Conventionally 0=black and 1=white, but we read
    the palette to be sure."""
    row_size = ((src_w + 31) // 32) * 4
    out = bytearray(dst_w * dst_h // 8)

    # Read the palette (2 RGBQUAD entries of 4 bytes each, after DIB header)
    # DIB header is at offset 14, size 40 bytes -> palette at 14+40 = 54
    pal0 = int.from_bytes(data[54:57], "little")   # BGR of index 0
    pal1 = int.from_bytes(data[58:61], "little")   # BGR of index 1
    # Darkest index = black (bit 1 in our framebuffer)
    dark_idx = 0 if pal0 < pal1 else 1

    for dy in range(dst_h):
        sy = dy * src_h // dst_h
        src_row = sy if top_down else (src_h - 1 - sy)
        row_start = offset + src_row * row_size

        for dx in range(dst_w):
            sx = dx * src_w // dst_w
            byte_idx = row_start + (sx >> 3)
            if byte_idx >= len(data):
                break
            bit = (data[byte_idx] >> (7 - (sx & 7))) & 1
            if bit == dark_idx:
                out_byte = (dy * dst_w + dx) >> 3
                out[out_byte] |= 1 << (7 - (dx & 7))

    return out


def load_slot(slot):
    """Load a raw 1-bit wallpaper from flash (/wp/slot_N.bin).

    Returns a 12480-byte bytearray, or None if the slot does not exist."""
    path = "/wp/slot_%d.bin" % int(slot)
    try:
        with open(path, "rb") as f:
            data = f.read()
        if len(data) == RAW_SIZE:
            return bytearray(data)
    except OSError:
        pass
    return None


def save_slot(slot, raw_data):
    """Save a raw 1-bit wallpaper to flash (/wp/slot_N.bin)."""
    path = "/wp/slot_%d.bin" % int(slot)
    # Make sure the directory exists
    try:
        import os
        os.mkdir("/wp")
    except OSError:
        pass
    with open(path, "wb") as f:
        f.write(raw_data)


def list_slots():
    """Return the list of wallpaper slots present on flash."""
    slots = []
    for n in range(10):
        if load_slot(n) is not None:
            slots.append(n)
    return slots


def delete_slot(slot):
    """Delete a wallpaper slot from flash."""
    import os
    path = "/wp/slot_%d.bin" % int(slot)
    try:
        os.remove(path)
        return True
    except OSError:
        return False
