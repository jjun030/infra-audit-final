"""Spool edge cases found in the 2026-12-07 independent review (added 2026-12-07).

1. Same ID, same body: a retry is kept. Same ID, different body: a conflict, and the earlier record stays.
2. Copies that already disagree are neither sent nor overwritten nor deleted.
3. Two names for one real file (same path, symlink, hard link) are one copy, not two.
4. Spools that cannot be read during a run raise an error that differs from "0 waiting".
5. Recovery from the one surviving copy still works and refills a replaced device.

Local only: synthetic events, loopback TLS store and collector, folders in a temporary directory (a mock, not two
physical devices). Writes evidence/local/30-spool-conflict.json when AUDITLAB_WRITE_EVIDENCE=1.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)

from experiment import Lab, event  # noqa: E402
from sender import Sender, SpoolError  # noqa: E402
from service import pack  # noqa: E402

RESULTS = {}


def rows(spool):
    with closing(sqlite3.connect(spool)) as db:
        return {i: json.loads(b) for i, b in db.execute("SELECT id, body FROM pending")}


def lose(folder):
    shutil.rmtree(folder)
    folder.write_bytes(b"")


class SpoolConflict(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-conflict-")
        self.work = Path(self.temp.name)
        self.lab = Lab(self.work)
        self.lab.start("store")
        self.a, self.b = self.work / "device-a", self.work / "device-b"
        self.a.mkdir()
        self.b.mkdir()
        self.pa, self.pb = str(self.a / "spool.db"), str(self.b / "spool.db")

    def tearDown(self):
        self.lab.close()
        self.temp.cleanup()

    def sender(self, mirror="default"):
        mirror = self.pb if mirror == "default" else mirror
        return Sender(self.pa, [self.lab.urls["a"]], self.lab.tokens["write"], str(self.lab.cert), mirror=mirror)

    def cli(self, *extra, mirror=None):
        config = self.work / "sender.json"
        config.write_text(json.dumps(dict(endpoints=[self.lab.urls["a"]], token=self.lab.tokens["write"],
                                          ca=str(self.lab.cert), mirror=mirror or self.pb)))
        done = subprocess.run([sys.executable, "app/sender.py", str(config), self.pa, *extra],
                              capture_output=True, text=True, timeout=60)
        return done.returncode, json.loads(done.stdout)

    def test_same_id_same_body_is_kept_different_body_is_a_conflict(self):
        sender = self.sender()
        ok = event(session="spool")
        first = sender.enqueue(ok)
        retry = sender.enqueue(dict(ok))
        denied = dict(ok, result="denied")
        clash = sender.enqueue(denied)
        self.assertEqual(first, {"status": "kept", "copies": 2, "required": 2, "kept": True})
        self.assertEqual(retry, first)
        self.assertEqual(clash, {"status": "conflict", "copies": 0, "required": 2, "kept": False})
        for spool in (self.pa, self.pb):
            self.assertEqual(rows(spool), {ok["id"]: ok})  # "ok" kept, "denied" not written
        # The CLI refuses it too: exit 4, and the earlier record is still the only one.
        (self.work / "event.json").write_text(json.dumps(denied))
        code, report = self.cli("--event", str(self.work / "event.json"))
        self.assertEqual(code, 4)
        self.assertEqual(report["kept"]["status"], "conflict")
        for spool in (self.pa, self.pb):
            self.assertEqual(rows(spool)[ok["id"]]["result"], "ok")
        RESULTS["same_id"] = dict(retry_same_body=retry, different_body=clash, cli_exit_code=code,
                                  both_spools_still_hold="result=ok")

    def test_copies_that_already_disagree_are_left_alone(self):
        self.lab.start("a")
        sender = self.sender()
        ok, plain = event(session="spool"), event(session="spool")
        sender.enqueue(ok)
        sender.enqueue(plain)
        with closing(sqlite3.connect(self.pb)) as db, db:  # e.g. the mirror was restored from another PC
            db.execute("UPDATE pending SET body=? WHERE id=?", (pack(dict(ok, result="denied")), ok["id"]))
        restarted = self.sender()
        self.assertEqual(restarted.spooled(), 2)
        self.assertEqual(restarted.conflicts, [ok["id"]])
        outcome = restarted.drain()
        self.assertEqual(len(outcome), 1)  # only the clean event is sent
        with closing(sqlite3.connect(self.lab.db)) as db:
            stored = {r[0] for r in db.execute("SELECT id FROM events")}
        self.assertNotIn(ok["id"], stored)
        self.assertIn(plain["id"], stored)
        self.assertEqual(rows(self.pa)[ok["id"]]["result"], "ok")
        self.assertEqual(rows(self.pb)[ok["id"]]["result"], "denied")
        code, report = self.cli()
        self.assertEqual(report["conflicts"], 1)
        RESULTS["divergent_copies"] = dict(sent=len(outcome), conflict_sent=False, primary_kept="ok",
                                           mirror_kept="denied", cli_conflicts=report["conflicts"])

    def test_one_real_file_is_one_copy(self):
        cases = {}
        try:
            os.symlink(self.pa, self.work / "link.db")
            links = True
        except OSError:  # Windows without symlink rights: the other three cases still run
            links = False
        Sender(self.pa, [self.lab.urls["a"]], self.lab.tokens["write"], str(self.lab.cert))  # create the file
        os.link(self.pa, self.work / "hard.db")
        for label, mirror in (("same path", self.pa), ("other spelling", str(self.a / "." / "spool.db")),
                              ("symlink", str(self.work / "link.db")), ("hard link", str(self.work / "hard.db"))):
            if label == "symlink" and not links:
                continue
            sender = self.sender(mirror)
            result = sender.enqueue(event(session="spool"))
            self.assertTrue(sender.same_file, label)
            self.assertEqual(result, {"status": "partial", "copies": 1, "required": 2, "kept": False}, label)
            cases[label] = result
        code, report = self.cli("--event", str(self._event_file()), mirror=str(self.work / "hard.db"))
        self.assertEqual(code, 3)
        self.assertTrue(report["same_file"])
        RESULTS["same_file"] = dict(cases=cases, cli_exit_code=code)

    def _event_file(self):
        path = self.work / "one.json"
        path.write_text(json.dumps(event(session="spool")))
        return path

    def test_unreadable_spools_are_an_error_not_zero_waiting(self):
        empty = self.sender()
        self.assertEqual(empty.spooled(), 0)  # really nothing waiting
        sender = self.sender()
        sender.enqueue(event(session="spool"))
        lose(self.a)
        lose(self.b)
        with self.assertRaises(SpoolError):
            sender.spooled()
        with self.assertRaises(SpoolError):
            sender.drain()
        # One copy unreadable: still served from the other, and reported.
        self.a.unlink()
        self.b.unlink()
        self.a.mkdir()
        self.b.mkdir()
        again = self.sender()
        again.enqueue(event(session="spool"))
        lose(self.b)
        self.assertEqual(again.spooled(), 1)
        self.assertEqual(again.unreadable, 1)
        lose(self.a)
        code, report = self.cli()
        self.assertEqual(code, 5)
        self.assertEqual(report["error"], "spool unreadable")
        RESULTS["unreadable"] = dict(empty_spool_waiting=0, both_unreadable="SpoolError", one_unreadable=dict(waiting=1, unreadable=1),
                                     cli_exit_code=code)

    def test_recovery_from_the_surviving_copy_refills_a_replaced_device(self):
        sender = self.sender()
        items = [event(session="spool") for _ in range(10)]
        for item in items:
            sender.enqueue(item)
        lose(self.a)
        self.a.unlink()
        self.a.mkdir()  # a new, empty device in place of the lost one
        restarted = self.sender()
        self.assertEqual(restarted.spooled(), 10)
        self.assertEqual(set(rows(self.pa)), {i["id"] for i in items})  # refilled from the mirror
        self.lab.start("a")
        self.assertTrue(all(ok for ok, _ in restarted.drain()))
        with closing(sqlite3.connect(self.lab.db)) as db:
            stored = [r[0] for r in db.execute("SELECT id FROM events")]
        self.assertEqual(set(stored), {i["id"] for i in items})
        self.assertEqual(len(stored), len(set(stored)))
        RESULTS["recovery"] = dict(expected=10, refilled_primary=10, stored=len(set(stored)), duplicates=len(stored) - len(set(stored)))


def tearDownModule():
    if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and RESULTS:
        out = ROOT / "evidence" / "local" / "30-spool-conflict.json"
        out.write_text(json.dumps({"scope": "local, synthetic events, folders in one temporary directory (mock, not two "
                                            "physical devices); code of 2026-12-07", "results": RESULTS},
                                  ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
