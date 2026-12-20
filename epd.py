# MicroPython driver for WeAct Studio 3.7" 240x416 e-paper (UC8253 controller,
# GDEY037T03 panel) on Seeed XIAO ESP32-S3.
#
# Porting from WeAct vendor reference "3D7_BW_240X416_8253-DU" + experimental
# findings from this session:
#
# 1. machine.SPI hardware: MicroPython v1.29.0 on XIAO ESP32-S3 hard
#    faults on first write() -> SoftSPI is used (bit-bang). At 2MHz
#    baudrate the effective speed is ~1.2 Mbps (81ms for 12480 bytes).
# 2. RAM is written with command 0x13 (bit 1 = black) and the entire
#    image must be written (12480 bytes): partial writes start from an
#    unknown address and corrupt the content.
# 3. The glass is mounted rotated 180 degrees relative to the connector:
#    display(rotate180=True) (default) straightens text and graphics.
# 4. The "slow update" waveform (TSSET 0x53) does not fully drive the
#    pixels if the previous state is very different (ghosting): with
#    prime=True a full-black pass is done first to resync.
# 5. BUSY: low = busy, high = ready. After deep sleep (0x07 0xA5)
#    a generous reset pulse (50 ms) is needed for wake-up.
#
# Wiring (XIAO ESP32-S3):
#   SDA (MOSI) -> D10 = GPIO9
#   SCL (SCK)  -> D8  = GPIO7
#   CS         -> D1  = GPIO2
#   DC         -> D3  = GPIO4
#   RES        -> D4  = GPIO5
#   BUSY       -> D5  = GPIO6
#   VCC -> 3V3, GND -> GND

import time
import framebuf
from machine import Pin, SoftSPI

# UC8253 commands
PSR = 0x00        # panel setting
PWR_OFF = 0x02    # power off
PWR_ON = 0x04     # power on
DSL = 0x07        # deep sleep (0xA5)
RAM_NEW = 0x13    # RAM new content (bit 1 = black)
REFRESH = 0x12    # display refresh
CDI = 0x50        # VCOM and data interval
CCSET = 0xE0      # cascade setting (TSFIX)
TSSET = 0xE5      # force temperature (waveform "slow update")


class EPD_3in7:
    WIDTH = 240
    HEIGHT = 416
    _LINE_BYTES = 30              # 240/8
    _RAM_BYTES = 30 * 416         # 12480

    def __init__(self, cs=2, dc=4, rst=5, busy=6, sck=7, mosi=9, miso=8,
                 spi=None, baudrate=2_000_000):
        if spi is None:
            # SoftSPI: software bit-bang, no DMA (MicroPython v1.29 bug)
            # miso does not exist on e-paper: dummy free pin (D9/GPIO8)
            self.spi = SoftSPI(baudrate=baudrate, polarity=0, phase=0,
                               sck=Pin(sck, Pin.OUT), mosi=Pin(mosi, Pin.OUT),
                               miso=Pin(miso, Pin.IN))
        else:
            self.spi = spi
        self.cs = Pin(cs, Pin.OUT, value=1)
        self.dc = Pin(dc, Pin.OUT, value=0)
        self.rst = Pin(rst, Pin.OUT, value=1)
        self.busy = Pin(busy, Pin.IN)
        # framebuffer: bit 1 = black
        self.buffer = bytearray(self._RAM_BYTES)
        self.fb = framebuf.FrameBuffer(self.buffer, self.WIDTH,
                                       self.HEIGHT, framebuf.MONO_HMSB)

    # ---------- low level ----------

    def _command(self, cmd, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([cmd]))
        if data is not None:
            self.dc(1)
            self.spi.write(data if isinstance(data, (bytes, bytearray))
                          else bytes(data))
        self.cs(1)

    def _wait_busy(self, what="busy", timeout_ms=10000):
        # BUSY: low = busy, high = ready (verified experimentally)
        t0 = time.ticks_ms()
        while self.busy.value() == 0:
            if time.ticks_diff(time.ticks_ms(), t0) > timeout_ms:
                raise RuntimeError("EPD timeout BUSY: " + what)
            time.sleep_ms(5)
        return time.ticks_diff(time.ticks_ms(), t0)

    def _reset(self):
        self.rst(1)
        time.sleep_ms(50)
        self.rst(0)
        time.sleep_ms(50)   # generous wake-up (also from deep sleep)
        self.rst(1)
        time.sleep_ms(50)

    def _cycle(self):
        """Vendor refresh (WeAct reference): TSSET 0x53 + CDI 0x47.
        Verified: CDI 0x47 -> strong drive (full blacks); CDI 0x97 ->
        everything washed out; without CCSET/TSSET refresh clears to white."""
        self._command(CDI, [0x47])          # VCOM/data interval vendor
        self._command(CCSET, [0x02])        # TSFIX (necessary!)
        self._command(TSSET, [0x53])        # waveform "slow update"
        self._command(PWR_ON)
        t = self._wait_busy("power on")
        print("  busy[power-on]: %d ms" % t)
        time.sleep_ms(20)
        self._command(REFRESH)
        time.sleep_ms(20)
        t = self._wait_busy("refresh")
        print("  busy[refresh]: %d ms" % t)
        self._command(PWR_OFF)
        t = self._wait_busy("power off")
        print("  busy[power-off]: %d ms" % t)
        time.sleep_ms(20)

    # ---------- 180 degree rotation ----------

    _BITREV = None

    @classmethod
    def _bitrev(cls):
        if cls._BITREV is None:
            def rev8(i):
                r = 0
                for _ in range(8):
                    r = (r << 1) | (i & 1)
                    i >>= 1
                return r
            cls._BITREV = bytes(rev8(i) for i in range(256))
        return cls._BITREV

    def _rot180(self, buf):
        """Transform the buffer for glass mounting:
        vertical flip (row 0 at bottom) + bit order inversion
        (panel uses LSB = leftmost pixel, framebuffer MSB).
        Byte order within the row stays unchanged."""
        rev = self._bitrev()
        lb = self._LINE_BYTES
        out = bytearray(len(buf))
        for y in range(self.HEIGHT):
            src = (self.HEIGHT - 1 - y) * lb
            dst = y * lb
            for i in range(lb):
                out[dst + i] = rev[buf[src + i]]
        return out

    # ---------- public API ----------

    def init(self):
        """Reset + init UC8253 (WeAct vendor sequence)."""
        self._reset()
        self._wait_busy("reset", timeout_ms=5000)
        self._command(PSR, [0xD7, 0x0E])   # panel setting (verified)
        self._command(CDI, [0x47])         # VCOM/data interval
        print("EPD: init ok (UC8253 240x416)")

    def display(self, prime=False, rotate180=True):
        """Send framebuffer and do a full refresh (~2.5 s).

        rotate180=True (default): straightens the image relative to
        glass mounting in the module.
        prime=True: first a full-black pass (resyncs the controller
        internal state, ~3 s extra) then the image.
        """
        t0 = time.ticks_ms()
        data = self._rot180(self.buffer) if rotate180 else self.buffer
        if prime:
            self._command(RAM_NEW, b"\xff" * self._RAM_BYTES)   # all black
            self._cycle()
            time.sleep_ms(300)
        self._command(RAM_NEW, data)
        self._cycle()
        print("EPD: refresh completed in", time.ticks_diff(time.ticks_ms(), t0), "ms")

    def sleep(self):
        """Controller deep sleep (image stays on screen)."""
        self._command(DSL, [0xA5])
        print("EPD: deep sleep")

    # ---------- graphic helpers (bit 1 = black) ----------

    def clear(self):
        self.fb.fill(0)


def text_scaled(fb, s, x, y, scale=1):
    """Write text with built-in 8x8 font, scaled by `scale` (integer)."""
    if scale == 1:
        fb.text(s, x, y, 1)
        return
    w = len(s) * 8
    tmp = framebuf.FrameBuffer(bytearray(w + 8), w, 8, framebuf.MONO_HMSB)
    tmp.text(s, 0, 0, 1)
    for yy in range(8):
        for xx in range(w):
            if tmp.pixel(xx, yy):
                fb.fill_rect(x + xx * scale, y + yy * scale, scale, scale, 1)
