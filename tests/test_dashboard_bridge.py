"""Looking at the dashboard through the bridge changes nothing; only a real agent heartbeat does (added 2026-12-06).

Local only: loopback store and collector with fake tokens.
"""
import contextlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools"), str(ROOT / "tools" / "school")]
os.chdir(ROOT)

import dashboard_bridge  # noqa: E402
from experiment import Lab, event, free_port  # noqa: E402
from service import request  # noqa: E402


class Bridge(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-bridge-")
        self.lab = Lab(Path(self.temp.name))
        self.lab.start("store")
        self.lab.start("a")
        client = dict(collectors={"collector-2": self.lab.urls["a"]}, ca=str(self.lab.cert),
                      read_token=self.lab.tokens["read"], write_token=self.lab.tokens["write"])
        self.port = free_port()
        self.server = dashboard_bridge.build(client, port=self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.lab.close()
        self.temp.cleanup()

    def state(self):
        with contextlib.closing(sqlite3.connect(self.lab.db)) as db:
            return db.execute("SELECT events, heartbeat FROM totals").fetchone()

    def view(self):
        url = f"http://127.0.0.1:{self.port}/summary"
        req = urllib.request.Request(url, headers={"Sec-Fetch-Site": "same-origin", "Host": f"127.0.0.1:{self.port}"})
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read())

    def test_viewing_is_read_only_and_a_real_heartbeat_counts(self):
        before = self.state()
        views = [self.view() for _ in range(5)]
        self.assertEqual(self.state(), before)
        self.assertTrue(all(v["observation"] == "unknown" for v in views))
        beat = event(action="heartbeat", session="agent")
        self.assertEqual(request(self.lab.urls["a"] + "/events", "POST", self.lab.tokens["write"], beat,
                                 context=self.lab.tls)[0], 201)
        after = self.state()
        self.assertEqual(after[0], before[0] + 1)
        self.assertIsNotNone(after[1])
        self.assertEqual(self.view()["observation"], "active")
        if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1":
            (ROOT / "evidence" / "local" / "26-dashboard-read-only.json").write_text(json.dumps(dict(
                scope="local loopback, code of 2026-12-06",
                before_views=dict(events=before[0], heartbeat=before[1]), after_5_views=dict(events=self.state()[0] - 1),
                observation_while_viewing=[v["observation"] for v in views],
                after_agent_heartbeat=dict(events=after[0], heartbeat_set=after[1] is not None,
                                           observation=self.view()["observation"])), indent=1), encoding="utf-8")

    def test_reads_the_final_vpc_config_first(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, marker in (("pki", "old"), ("pki-vpc", "vpc")):
                (Path(folder) / name).mkdir()
                (Path(folder) / name / "client.json").write_text(json.dumps({"which": marker}))
            self.assertEqual(dashboard_bridge.client_config(Path(folder))["which"], "vpc")


if __name__ == "__main__":
    unittest.main()
