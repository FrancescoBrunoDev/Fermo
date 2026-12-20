# Renderer self-test on display: draws three test screens
# (without network) and prints the last buffer in base64, so from PC you can
# verify with tools/preview.py what will be shown.
#
#   mpremote connect /dev/ttyACM1 exec "import selftest; selftest.run()"

import time

import epd
import render
import sources

VIEWS_PRINT = [
    {"title": "U1", "big": "PRINTING", "pct": "42%",
     "progress": 0.42,
     "lines": ["portasau+single+hook_PLA",
               "42% · layer 48/115 · ETA 1h07",
               "nozzle 205/210C · bed 59/60C"],
     "err": ""},
    {"title": "NOTE", "big": "PLA", "pct": "", "progress": None,
     "lines": ["brass nozzle, 0.4mm"], "err": ""},
]

VIEWS_NOTIFICATIONS = [
    {"title": "Notifications", "big": "2 received", "pct": "", "progress": None,
     "lines": ["[14:32] build ready on main",
               "  all tests green",
               "[12:10] Print finished"],
     "err": ""},
]

VIEWS_OFFLINE = [
    {"title": "Go", "big": "", "pct": "", "progress": None, "lines": [],
     "err": "api key missing"},
    {"title": "Printer", "big": "", "pct": "", "progress": None, "lines": [],
     "err": "[Errno 104] ECONNRESET"},
    {"title": "Clock", "big": "--:--", "pct": "", "progress": None,
     "lines": ["time not synced"], "err": ""},
]


def run(pause_s=5, dump_b64=True):
    d = epd.EPD_3in7()
    d.init()
    screens = [
        ("3D Print", VIEWS_PRINT),
        ("Notifications", VIEWS_NOTIFICATIONS),
        ("Diagnostics", VIEWS_OFFLINE),
    ]
    for i, (title, views) in enumerate(screens):
        render.draw_list(d.fb, d.buffer, views, "192.168.188.71 · upd 14:32", "14:32")
        print("selftest: screen %d '%s'" % (i + 1, title))
        d.display(prime=(i == 0))
        time.sleep(pause_s)
    if dump_b64:
        import ubinascii
        print("B64BEGIN")
        print(ubinascii.b2a_base64(bytes(d.buffer)).decode().strip())
        print("B64END")
    d.sleep()
    print("selftest: completed")


if __name__ == "__main__":
    run()
