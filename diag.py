# E-paper panel geometry diagnostics: block patterns + per-phase timings.
# Does NOT send the panel to deep sleep: stays awake for subsequent tests.
import time
from machine import Pin, SoftSPI

spi = SoftSPI(baudrate=500_000, polarity=0, phase=0,
              sck=Pin(7, Pin.OUT), mosi=Pin(9, Pin.OUT), miso=Pin(8, Pin.IN))
cs = Pin(2, Pin.OUT, value=1)
dc = Pin(4, Pin.OUT, value=0)
rst = Pin(5, Pin.OUT, value=1)
busy = Pin(6, Pin.IN)


def cmd(c, d=None):
    cs(0)
    dc(0)
    spi.write(bytes([c]))
    if d is not None:
        dc(1)
        spi.write(d if isinstance(d, (bytes, bytearray)) else bytes(d))
    cs(1)


def wait_idle(what, timeout=8000):
    t0 = time.ticks_ms()
    while busy.value() == 0:
        if time.ticks_diff(time.ticks_ms(), t0) > timeout:
            raise RuntimeError("busy " + what)
        time.sleep_ms(5)
    dt = time.ticks_diff(time.ticks_ms(), t0)
    print("  busy[%s]: %d ms (current level=%d)" % (what, dt, busy.value()))
    return dt


def reset_pulse():
    rst(1)
    time.sleep_ms(50)
    rst(0)
    time.sleep_ms(50)     # generous wake-up from deep sleep
    rst(1)
    time.sleep_ms(50)


def run():
    print("BUSY at rest:", busy.value())
    reset_pulse()
    wait_idle("reset", 5000)
    cmd(0x12)              # SWRESET
    time.sleep_ms(20)
    cmd(0x01, [0x27, 0x01, 0x00])
    cmd(0x11, [0x03])
    cmd(0x3C, [0x05])
    cmd(0x21, [0x00, 0x80])
    cmd(0x18, [0x80])
    # window 16 bytes x 250 rows (the config that actually wrote in the past)
    cmd(0x11, [0x03])
    cmd(0x44, [0x00, 0x0F])
    cmd(0x45, [0x00, 0x00, 0xF9, 0x00])
    cmd(0x4E, [0x00])
    cmd(0x4F, [0x00, 0x00])

    # diagnostic pattern: 250 rows of 16 bytes
    W = b"\x00" * 16
    B = b"\xff" * 16
    lines = []
    for i in range(250):
        if i < 16:
            lines.append(W)                       # A: full (white)
        elif i < 32:
            lines.append(B)                       # B: full (black)
        elif i < 48:
            lines.append(b"\xff" + b"\x00" * 15)  # C: left bar
        elif i < 64:
            lines.append(b"\x00" * 15 + b"\xff")  # D: right bar
        elif i < 80:
            lines.append(b"\xaa" * 16)            # E: fine stripes
        elif i < 96:
            lines.append(b"\xf0" * 16)            # F: coarse stripes
        elif i < 112:
            b = bytearray(16)
            b[i % 16] = 0xff
            lines.append(bytes(b))                # G: diagonal
        elif i < 128:
            lines.append(B if i % 2 else W)       # H: horizontal bands
        elif i < 144:
            lines.append(b"\x55" * 16)            # I: dither
        else:
            lines.append(W)                       # J: full
    data = b"".join(lines)
    print("pattern:", len(data), "bytes")

    t0 = time.ticks_ms()
    cmd(0x24, data)
    print("  RAM write: %d ms" % time.ticks_diff(time.ticks_ms(), t0))
    cmd(0x22, [0xF8])
    cmd(0x20)
    wait_idle("power-on")
    cmd(0x22, [0xF4])
    cmd(0x20)
    wait_idle("refresh")
    print("DIAGNOSTICS COMPLETED (panel left awake)")


run()
