# Original graphics demo of the project (before the framework): draws
# text, circles and patterns to verify geometry and orientation.
#   mpremote connect /dev/ttyACM1 exec "import demo; demo.main()"

import time

from epd import EPD_3in7, text_scaled

DATETIME = "December 17, 2026"


def draw(fb, W, H):
    fb.fill(0)                      # white (bit 0)
    fb.rect(1, 1, W - 2, H - 2, 1)  # outer frame
    fb.rect(4, 4, W - 8, H - 8, 1)  # inner frame

    text_scaled(fb, "Hello", 56, 22, 4)
    text_scaled(fb, "Fermo!", 40, 68, 2)
    fb.hline(16, 102, W - 32, 1)

    y = 118
    for s in ("XIAO ESP32-S3", "MicroPython v1.29.0",
              'WeAct 3.7" ePaper 240x416', "Controller UC8253", DATETIME):
        fb.text(s, 16, y, 1)
        y += 14
    fb.hline(16, y + 4, W - 32, 1)

    for r in (48, 38, 28, 18, 8):
        fb.ellipse(72, y + 96, r, r, 1, False)

    for yy in range(10):
        for xx in range(10):
            if (xx + yy) % 2 == 0:
                fb.fill_rect(152 + xx * 8, y + 56 + yy * 8, 8, 8, 1)

    yb = 372
    for i in range(8):
        x = 16 + i * 26
        gap = 8 - i
        for yy in range(0, 20, gap):
            fb.hline(x, yb + yy, 24, 1)

    fb.text("persists without power", 16, 400, 1)


def main():
    t0 = time.ticks_ms()
    d = EPD_3in7()
    d.init()
    draw(d.fb, d.WIDTH, d.HEIGHT)
    print("demo: buffer ready,", time.ticks_diff(time.ticks_ms(), t0), "ms")
    d.display(prime=True)
    print("demo: completed in", time.ticks_diff(time.ticks_ms(), t0), "ms")
