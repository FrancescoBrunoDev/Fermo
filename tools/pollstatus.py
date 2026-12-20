#!/usr/bin/env python3
"""Sample device /api/status every N seconds (debug use)."""
import json
import sys
import time
import urllib.request

url = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.188.71/api/status"
n = int(sys.argv[2]) if len(sys.argv) > 2 else 12
step = float(sys.argv[3]) if len(sys.argv) > 3 else 15
for i in range(n):
    try:
        with urllib.request.urlopen(url, timeout=4) as r:
            d = json.load(r)
        print("t+%03ds: up %ds · ref %d · cur %-8s · notif %d · heap %.1fM"
              % (i * step, d["uptime_s"], d["refreshes"], d["cur_list"],
                 d["notifications"], d["heap"] / 1e6))
    except Exception as e:
        print("t+%03ds: ERROR %s" % (i * step, e))
    if i < n - 1:
        time.sleep(step)
