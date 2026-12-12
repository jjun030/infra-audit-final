"""Temporary loopback bridge, so a browser can show the deployed dashboard.

The browser cannot trust the assignment's private CA and must not be given the token. The bridge
verifies that CA itself, adds the read-only token server-side, and stops by itself after 4 minutes.

Reading is read-only (2026-12-06): opening or refreshing the page no longer posts a heartbeat with the write
token, so looking at the dashboard cannot change the event count or the observation state. Only a real agent
heartbeat does. The final VPC client config is <work>/pki-vpc/client.json; the earlier Shared Network one in
<work>/pki is used only when the VPC one does not exist.

  python -I dashboard_bridge.py [COLLECTOR]     # default collector-2
"""
import http.client
import json
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

work = Path(__file__).resolve().parent
PORT = 18780


def client_config(folder=work):
    for name in ("pki-vpc", "pki"):
        path = folder / name / "client.json"
        if path.exists():
            return json.loads(path.read_text())
    raise SystemExit(f"no client.json in {folder / 'pki-vpc'} or {folder / 'pki'}: deploy first")


def build(client, collector="collector-2", port=PORT):
    base = client["collectors"][collector]
    target = urlsplit(base)
    tls = ssl.create_default_context(cafile=client["ca"])
    host = f"127.0.0.1:{port}"

    class Bridge(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path not in ("/", "/summary") or self.headers.get("Host") != host:
                self.send_error(404)
                return
            headers = {}
            if self.path == "/summary":
                if self.headers.get("Sec-Fetch-Site") != "same-origin":
                    self.send_error(403)
                    return
                headers["Authorization"] = "Bearer " + client["read_token"]
            conn = http.client.HTTPSConnection(target.hostname, target.port, context=tls, timeout=5)
            conn.request("GET", self.path, headers=headers)
            response = conn.getresponse()
            data = response.read()
            conn.close()
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Bridge)


if __name__ == "__main__":
    server = build(client_config(), sys.argv[1] if len(sys.argv) > 1 else "collector-2")
    threading.Thread(target=lambda: (time.sleep(240), server.shutdown()), daemon=True).start()
    print(f"bridge on http://127.0.0.1:{PORT} for 240 s", flush=True)
    server.serve_forever()
    print("bridge stopped")
