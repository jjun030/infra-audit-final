"""Check the dashboard's loopback launch and synthetic event boundary."""
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("audit_console", ROOT / "tools/console/run.py")
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)


class ConsoleRoutes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = console.Console(Path(folder.name))
        server = console.server_for(self.app)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def api(self, path, data=None, **headers):
        request = Request(self.url + path, headers={"Sec-Fetch-Site": "same-origin",
                          "Origin": self.url, "X-Console-Token": self.app.token, **headers},
                          data=None if data is None else json.dumps(data).encode())
        try:
            with urlopen(request) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_event_replay_keeps_one_row(self):
        event = {"id":"console-test", "session":"console-fixture", "at":console.service.now(),
                 "action":"heartbeat", "result":"ok"}
        self.assertEqual(self.api("/events", event)[0], 201)
        self.assertTrue(self.api("/events", event)[1]["duplicate"])
        self.assertEqual(self.api("/summary")[1]["events"], 1)
        self.assertEqual(self.api("/events", dict(event, session="production"))[0], 400)

    def test_origin_token_and_scenario_boundary(self):
        for header in ({"Origin":"http://another.invalid"}, {"X-Console-Token":""}):
            self.assertEqual(self.api("/console/jobs", {"scenario":"surge"}, **header)[0], 403)
        self.assertEqual(self.api("/console/info", **{"Sec-Fetch-Site":"cross-site"})[0], 403)
        self.assertEqual(self.api("/console/jobs", {"scenario":["surge"]})[0], 404)
        self.assertIsNone(self.api("/console/job")[1])
