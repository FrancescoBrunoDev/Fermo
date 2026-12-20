#!/usr/bin/env python3
"""Read the XIAO serial console for N seconds without touching the REPL
(mpremote exec does soft-reset and would stop main.py; here read-only).
Reopens the port if the device re-enumerates USB (reset/reboot).

    .venv/bin/python3 tools/monitor.py /dev/ttyACM1 30
"""

import sys
import time

import serial


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyACM1"
    dur = float(sys.argv[2]) if len(sys.argv) > 2 else 30
    t0 = time.time()
    ser = None
    while time.time() - t0 < dur:
        if ser is None:
            try:
                ser = serial.Serial(port, 115200, timeout=0.3)
            except (serial.SerialException, OSError):
                time.sleep(0.5)
                continue
        try:
            data = ser.read(4096)
            if data:
                sys.stdout.write(data.decode(errors="replace"))
                sys.stdout.flush()
        except (serial.SerialException, OSError):
            try:
                ser.close()
            except Exception:
                pass
            ser = None
            time.sleep(0.5)
    if ser:
        ser.close()


if __name__ == "__main__":
    main()
