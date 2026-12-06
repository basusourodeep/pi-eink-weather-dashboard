#!/usr/bin/env python3
"""Serves kindle_auto/ on :8000 like `python3 -m http.server`, and records the
battery level the Kindle reports when it fetches status.png?batt=NN&chg=0|1
into kindle_battery.json (read by make_status_minimal.py)."""
import http.server
import json
import os
import time
import urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(BASE, "kindle_auto")
BATTERY_FILE = os.path.join(BASE, "kindle_battery.json")
PORT = int(os.environ.get("PORT", "8000"))


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/status.png" and u.query:
            self._record_battery(urllib.parse.parse_qs(u.query))
        super().do_GET()

    def _record_battery(self, q):
        try:
            batt = int(q["batt"][0])
            if not 0 <= batt <= 100:
                return
            chg = q.get("chg", ["0"])[0] == "1"
            rec = {"batt": batt, "chg": chg, "t": time.time(), "ip": self.client_address[0]}
            tmp = BATTERY_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(rec, f)
            os.replace(tmp, BATTERY_FILE)
        except (KeyError, ValueError, OSError) as exc:
            self.log_message("battery record skipped: %s", exc)


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Serving {ROOT} on :{PORT}", flush=True)
    srv.serve_forever()
