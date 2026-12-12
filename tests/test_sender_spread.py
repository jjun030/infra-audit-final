"""The plain sender CLI spreads new writes over the collectors and fails over without loss or duplicates."""
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)

from experiment import Lab, event  # noqa: E402


class Recorder(ThreadingHTTPServer):
    """A TLS endpoint that acknowledges every event and remembers which IDs reached it."""

    daemon_threads = True

    def __init__(self, cert, key):
        super().__init__(("127.0.0.1", 0), Handler)
        self.ids = []
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.socket = context.wrap_socket(self.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.ids.append(body["id"])
        data = json.dumps({"id": body["id"], "accepted": True, "backed": True}).encode()
        self.send_response(201)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def cli(config, spool, item, folder):
    path = folder / f"{item['id']}.json"
    path.write_text(json.dumps(item))
    run = subprocess.run([sys.executable, "app/sender.py", str(config), str(spool), "--event", str(path)],
                         capture_output=True, text=True, timeout=60)
    return run.returncode, json.loads(run.stdout.strip().splitlines()[-1])


class Spread(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-spread-")
        self.work = Path(self.temp.name)
        self.lab = Lab(self.work)

    def tearDown(self):
        self.lab.close()
        self.temp.cleanup()

    def config(self, urls, retain=False):
        path = self.work / "client.json"
        path.write_text(json.dumps(dict(endpoints=urls, token=self.lab.tokens["write"], ca=str(self.lab.cert), retain=retain)))
        return path

    def test_separate_cli_runs_reach_both_collectors(self):
        one, two = Recorder(str(self.lab.cert), str(self.lab.key)), Recorder(str(self.lab.cert), str(self.lab.key))
        config = self.config([one.url, two.url])
        sent = []
        for _ in range(20):
            item = event()
            code, out = cli(config, self.work / "spool.db", item, self.work)
            self.assertEqual((code, out["delivered"], out["pending"]), (0, 1, 0))
            sent.append(item["id"])
        self.assertGreater(len(one.ids), 0)
        self.assertGreater(len(two.ids), 0)
        self.assertEqual(sorted(one.ids + two.ids), sorted(sent))  # each event exactly once
        one.shutdown()
        two.shutdown()

    def test_one_collector_down_loses_and_duplicates_nothing(self):
        self.lab.start("store")
        self.lab.start("a")
        self.lab.start("b")
        config = self.config([self.lab.urls["a"], self.lab.urls["b"]])
        self.lab.stop("a")
        sent = []
        for _ in range(12):
            item = event()
            code, out = cli(config, self.work / "spool.db", item, self.work)
            self.assertEqual((code, out["delivered"]), (0, 1))
            self.assertEqual(out["accepted_by"], {"2": 1})
            sent.append(item["id"])
        stored = self.lab.ids()
        self.assertEqual(sorted(stored), sorted(sent))
        self.assertEqual(len(stored), len(set(stored)))

    def test_retry_starts_at_the_same_collector(self):
        from sender import Sender

        sender = Sender(str(self.work / "s.db"), ["https://a", "https://b"], "t", str(self.lab.cert))
        item = event()
        self.assertEqual(sender.first_choice(item["id"]), sender.first_choice(item["id"]))


if __name__ == "__main__":
    unittest.main()
