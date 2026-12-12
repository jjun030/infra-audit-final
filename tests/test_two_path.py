"""Two entry paths (2026-12-09): the sender's path cooldown, and a short run of tools/two-path-test.py.

The full rounds (50 / 200 / 20 events, 3 x cut A, cut B, cut both) are evidence/local/39-two-path*.json; here a short
round checks that the tool still judges correctly. Loopback only, throw-away tokens.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
from sender import Sender  # noqa: E402
import experiment  # noqa: E402


class Cooldown(unittest.TestCase):
    def make(self, cooldown=5.0):
        self.now = [100.0]
        temp = tempfile.TemporaryDirectory(prefix="auditlab-cool-")
        self.addCleanup(temp.cleanup)
        lab_cert = Path(temp.name) / "ca.pem"
        lab = experiment.Lab(temp.name)  # only for a valid CA file; no service is started
        lab_cert.write_bytes(Path(lab.cert).read_bytes())
        return Sender(str(Path(temp.name) / "s.db"), ["https://127.0.0.1:1", "https://127.0.0.1:2"], "t",
                      str(lab_cert), retain=False, cooldown=cooldown, clock=lambda: self.now[0])

    def test_order_is_id_order_without_failures(self):
        s = self.make()
        self.assertEqual(s.order(0), s.endpoints)
        self.assertEqual(s.order(1), s.endpoints[::-1])

    def test_failed_path_goes_last_until_cooldown_ends(self):
        s = self.make()
        s.down[s.endpoints[0]] = self.now[0] + 5
        self.assertEqual(s.order(0), [s.endpoints[1], s.endpoints[0]])  # still tried, but last
        self.now[0] += 5.1
        self.assertEqual(s.order(0), s.endpoints)  # probed first again after the cooldown

    def test_network_failure_sets_cooldown_and_zero_disables_it(self):
        s = self.make()
        ok, attempts = s.deliver(dict(id="a" * 32, session="s", action="test", result="ok", at="2026-12-09T00:00:00+00:00"), 0)
        self.assertFalse(ok)
        self.assertEqual(attempts, 2)
        self.assertEqual(set(s.down), set(s.endpoints))  # both refused: both cooling, both still tried next time
        s = self.make(cooldown=0)
        s.deliver(dict(id="b" * 32, session="s", action="test", result="ok", at="2026-12-09T00:00:00+00:00"), 0)
        self.assertEqual(s.down, {})


class ShortRun(unittest.TestCase):
    def test_short_two_path_round(self):
        with tempfile.TemporaryDirectory(prefix="auditlab-2path-") as temp:
            out = Path(temp) / "two"
            done = subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "two-path-test.py"), "--rounds", "1",
                                   "--before", "5", "--during", "20", "--after", "6", "--out", str(out)],
                                  capture_output=True, timeout=300)
            self.assertEqual(done.returncode, 0, done.stdout.decode("utf-8", "replace")[-2000:])
            report = json.loads(out.with_suffix(".json").read_text("utf-8"))
        cut_a, cut_b, both = report["rounds"]
        self.assertEqual(cut_a["cut"], ["A"])
        self.assertEqual(cut_a["acked_by_path_during_cut"]["A"], 0)
        self.assertEqual(cut_a["server_acked_and_stored_during_cut"], 20)
        self.assertEqual(cut_b["acked_by_path_during_cut"]["B"], 0)
        self.assertEqual(both["server_acked_and_stored_during_cut"], 0)
        self.assertEqual(both["spool_only_during_cut"], 20)
        for m in report["rounds"]:
            self.assertEqual((m["missing_after_replay"], m["duplicate_rows"]), (0, 0))
            self.assertEqual(m["slo_misses"], [])


if __name__ == "__main__":
    unittest.main()
