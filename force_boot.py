#!/usr/bin/env python3
"""Force a clean hard reset via RTS/DTR and read the boot console."""
import serial, time, sys

port = "/dev/ttyACM1"
s = serial.Serial()
s.port = port
s.baudrate = 115200
# open without touching control signals (avoids reset-in-bootloader)
s.dtr = False
s.rts = False
s.open()
time.sleep(0.3)

# clear any residual states, then pulse RTS for a hard reset
s.rts = False
s.dtr = False
time.sleep(0.1)
s.rts = True   # transition: reset
time.sleep(0.05)
s.rts = False  # release EN
s.dtr = False

buf = b""
t0 = time.time()
while time.time() - t0 < 5:
    n = s.in_waiting
    if n:
        buf += s.read(n)
    time.sleep(0.05)

print("=== console output (5s) ===")
try:
    print(buf.decode("utf-8", "replace"))
except Exception as e:
    print("raw:", buf)
print("=== end ===")
