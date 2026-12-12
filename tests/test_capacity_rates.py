"""Capacity runs keep the 100-user planned peak apart from the rate each run offered, in old and new metrics.json.

Offline: no VM, no network. The remote run is replaced by a stub that returns rows in the harness's shape.
"""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("school_capacity", ROOT / "tools" / "school-capacity.py")
cap = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = cap
spec.loader.exec_module(cap)


def stub_run(target, name, count, timeout_ms, reads, rate, processes):
    rows = [dict(index=i, started_s=i / rate, completed_s=i / rate + .05) for i in range(count)]
    metrics = dict(name=name, offered_rps=rate, avg_rps=rate * .99, slo_misses=[])
    return name, rows, metrics


class CapacityRates(unittest.TestCase):
    def setUp(self):
        self.real_run = cap.school.run
        cap.school.run = stub_run

    def tearDown(self):
        cap.school.run = self.real_run

    def test_new_runs_record_planned_peak_and_offered_rate_apart(self):
        a = cap.capacity(None, "test", 240, 2)[2]
        b = cap.capacity(None, "test", 480, 2)[2]
        self.assertEqual((a["planned_peak_rps"], b["planned_peak_rps"]), (240, 240))
        self.assertEqual((a["offered_rps"], b["offered_rps"]), (240, 480))
        self.assertEqual((a["offered_of_planned"], b["offered_of_planned"]), (1, 2))
        self.assertNotIn("target_rps", a)
        self.assertEqual(json.loads(json.dumps(b))["offered_rps"], 480)  # survives the metrics.json round trip

    def test_saved_runs_from_before_the_change_still_read(self):
        found = {}
        for path in (ROOT / "evidence" / "school" / "resilience").glob("*-capacity-two-way-*rps-60s/metrics.json"):
            m = json.loads(path.read_text("utf-8"))
            self.assertIn("target_rps", m)  # old field name, left as saved
            found[m["offered_rps"]] = cap.planned_peak(m)
        self.assertEqual(found[240], 240)
        self.assertEqual(found[480], 240)  # a 480 RPS run is told apart by offered_rps, not by the old field

    def test_planned_peak_reads_both_formats(self):
        self.assertEqual(cap.planned_peak({"target_rps": 240.0, "offered_rps": 480}), 240)
        self.assertEqual(cap.planned_peak(cap.rates(480)), 240)
        self.assertEqual(cap.rates(480)["offered_rps"], 480)


if __name__ == "__main__":
    unittest.main()
