"""Events kept only in the client spool survive losing that spool, when a second copy exists (added 2026-12-06).

Local only: synthetic events, loopback TLS store and collector, and two spool folders in a temporary directory.
Making a folder unreadable stands in for losing a storage device. That is a directory-isolation mock, not a
measurement on two physical devices. Writes evidence/local/25-spool-mirror.json when AUDITLAB_WRITE_EVIDENCE=1.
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

RESULTS = {}


def lose(folder):
    """The device holding this folder is gone: the folder disappears and a plain file blocks its path."""
    shutil.rmtree(folder)
    folder.write_bytes(b"")


class SpoolMirror(unittest.TestCase):
    N = 40

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-spool-")
        self.work = Path(self.temp.name)
        self.lab = Lab(self.work)
        self.lab.start("store")
        self.a, self.b = self.work / "device-a", self.work / "device-b"
        self.a.mkdir()
        self.b.mkdir()

    def tearDown(self):
        self.lab.close()
        self.temp.cleanup()

    def sender(self, mirror=True):
        return Sender(str(self.a / "spool.db"), [self.lab.urls["a"]], self.lab.tokens["write"], str(self.lab.cert),
                      mirror=str(self.b / "spool.db") if mirror else None)

    def stored(self):
        with closing(sqlite3.connect(self.lab.db)) as db:
            return [row[0] for row in db.execute("SELECT id FROM events")]

    def test_primary_lost_before_send_and_backup(self):
        first = self.sender()
        sent = [event(session="spool") for _ in range(self.N)]
        results = [first.enqueue(item) for item in sent]  # the collector is down: nothing can be sent yet
        self.assertTrue(all(r == {"status": "kept", "copies": 2, "required": 2, "kept": True} for r in results))
        lose(self.a)  # primary spool gone before any send or backup
        self.lab.start("a")
        restarted = self.sender()  # a new process, started from the surviving copy
        self.assertEqual(restarted.spooled(), self.N)
        outcome = restarted.drain()
        stored = self.stored()
        expected = {item["id"] for item in sent}
        self.assertTrue(all(ok for ok, _ in outcome))
        self.assertEqual(set(stored), expected)
        self.assertEqual(len(stored) - len(set(stored)), 0)
        RESULTS["primary_lost_before_send"] = dict(expected=len(expected), stored=len(set(stored)),
                                                   missing=len(expected - set(stored)), duplicates=len(stored) - len(set(stored)),
                                                   enqueue_result=results[0])

    def test_replay_after_partial_send_creates_no_duplicates(self):
        self.lab.start("a")
        first = self.sender()
        sent = [event(session="spool") for _ in range(self.N)]
        for item in sent:
            first.enqueue(item)
        for item in sent[: self.N // 2]:
            self.assertTrue(first.deliver(item)[0])  # ACKed, but kept in the spool until a backup covers it
        lose(self.a)
        restarted = self.sender()
        self.assertEqual(restarted.spooled(), self.N)
        restarted.drain()
        stored = self.stored()
        self.assertEqual(set(stored), {item["id"] for item in sent})
        self.assertEqual(len(stored), len(set(stored)))
        RESULTS["half_sent_then_primary_lost"] = dict(expected=self.N, sent_before_loss=self.N // 2,
                                                      stored=len(set(stored)), duplicates=len(stored) - len(set(stored)))

    def test_mirror_write_failure_is_reported(self):
        self.lab.start("a")
        first = self.sender()
        lose(self.b)
        item = event(session="spool")
        result = first.enqueue(item)
        self.assertEqual(result, {"status": "partial", "copies": 1, "required": 2, "kept": False})
        # The CLI turns that into exit code 3, so a caller cannot report the event as safely kept.
        config = self.work / "sender.json"
        config.write_text(json.dumps(dict(endpoints=[self.lab.urls["a"]], token=self.lab.tokens["write"],
                                          ca=str(self.lab.cert), mirror=str(self.b / "spool.db"))))
        other = event(session="spool")
        (self.work / "event.json").write_text(json.dumps(other))
        cli = subprocess.run([sys.executable, "app/sender.py", str(config), str(self.a / "spool.db"),
                              "--event", str(self.work / "event.json")], capture_output=True, text=True, timeout=60)
        report = json.loads(cli.stdout)
        self.assertEqual(cli.returncode, 3)
        self.assertEqual(report["kept"], {"status": "partial", "copies": 1, "required": 2, "kept": False})
        RESULTS["mirror_write_fails"] = dict(enqueue_result=result, cli_exit_code=cli.returncode, cli_kept=report["kept"])

    def test_both_copies_lost_is_an_error_not_a_silent_success(self):
        first = self.sender()
        lose(self.a)
        lose(self.b)
        with self.assertRaises(SpoolError):
            first.enqueue(event(session="spool"))
        with self.assertRaises(SpoolError):
            self.sender()
        RESULTS["both_copies_lost"] = "SpoolError raised on enqueue and on start (not protected, not reported as kept)"

    def test_old_single_spool_still_reads(self):
        old = self.a / "spool.db"
        items = [event(session="spool") for _ in range(5)]
        with closing(sqlite3.connect(old)) as db, db:  # what the earlier sender wrote: one table, one file
            db.execute("CREATE TABLE pending(id TEXT PRIMARY KEY, body BLOB)")
            db.executemany("INSERT INTO pending VALUES (?,?)",
                           [(i["id"], json.dumps(i, sort_keys=True, separators=(",", ":")).encode()) for i in items])
        self.lab.start("a")
        legacy = self.sender(mirror=False)
        self.assertEqual(legacy.enqueue(event(session="spool")), {"status": "kept", "copies": 1, "required": 1, "kept": True})
        self.assertEqual(legacy.spooled(), 6)
        self.assertTrue(all(ok for ok, _ in legacy.drain()))
        self.assertEqual(set(self.stored()) >= {i["id"] for i in items}, True)
        # Adding a mirror later copies the waiting events into it on the next drain.
        upgraded = self.sender(mirror=True)
        upgraded.spooled()
        with closing(sqlite3.connect(self.b / "spool.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pending").fetchone()[0], 6)
        RESULTS["old_single_spool"] = "read and drained unchanged; a mirror added later receives the 6 waiting events"


def tearDownModule():
    if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1" and RESULTS:
        out = ROOT / "evidence" / "local" / "25-spool-mirror.json"
        out.write_text(json.dumps({"scope": "local, synthetic events, two folders in one temporary directory standing in "
                                            "for two devices (directory-isolation mock, not two physical devices); "
                                            "code of 2026-12-07 (enqueue result gained a status key)", "results": RESULTS},
                                  ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
