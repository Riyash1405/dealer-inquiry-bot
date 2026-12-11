"""Local mock dealership websites for testing without touching real dealers.

Each folder in tests/sites/ is served on its own port (so each looks like a
separate website). POSTs are recorded so tests can check that exactly one lead
with the right contact details arrived.

Run it by hand to click around:  python tests/fixture_server.py
"""
from __future__ import annotations

import json
import os
import threading
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Tuple

SITES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites")


class SiteHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output quiet
        pass

    def guess_type(self, path):
        base = os.path.basename(path)
        if path.endswith(".aspx") or "." not in base:
            return "text/html"
        return super().guess_type(path)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        if "json" in (self.headers.get("Content-Type") or ""):
            data = json.loads(raw or "{}")
        else:
            data = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
        path = urllib.parse.urlparse(self.path).path
        spam = bool((data.get("website") or "").strip())       # honeypot filled = bot
        self.server.submissions.append({"path": path, "data": data, "spam": spam})
        if path.endswith("/api/lead"):
            body = json.dumps({"ok": not spam}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        target = "/spam.html" if spam else (data.get("_next") or "/thank-you.htm")
        self.send_response(303)
        self.send_header("Location", target)
        self.end_headers()


def start_site(name: str) -> Tuple[ThreadingHTTPServer, str, List[Dict]]:
    handler = partial(SiteHandler, directory=os.path.join(SITES_DIR, name))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.submissions = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/", server.submissions


def site_names() -> List[str]:
    return sorted(d for d in os.listdir(SITES_DIR) if os.path.isdir(os.path.join(SITES_DIR, d)))


if __name__ == "__main__":
    servers = []
    for name in site_names():
        srv, url, _ = start_site(name)
        servers.append(srv)
        print(f"{name:8} {url}")
    print("Serving mock dealerships; Ctrl+C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
