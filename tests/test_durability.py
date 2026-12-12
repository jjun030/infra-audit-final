"""End-to-end tests over loopback TLS processes: python -m unittest discover -s tests -v"""
import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)  # Lab starts app/service.py by relative path

import backup  # noqa: E402
import healthcheck  # noqa: E402
from experiment import Lab, event  # noqa: E402
from sender import Sender  # noqa: E402


class Durability(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-test-")
        self.work = Path(self.temp.name)
        self.lab = Lab(self.work)
        self.lab.start("store")
        self.lab.start("a")
        self.cfg = dict(store=self.lab.urls["store"], ca=str(self.lab.cert),
                        backup_token=self.lab.tokens["backup"])
        self.sender = Sender(str(self.work / "spool.db"), [self.lab.urls["a"]],
                             self.lab.tokens["write"], str(self.lab.cert))

    def tearDown(self):
        self.lab.close()
        self.temp.cleanup()

    def send(self):
        item = event()
        self.sender.enqueue(item)
        self.assertTrue(self.sender.deliver(item)[0])
        return item["id"]

    def pull(self):
        return backup.pull(self.cfg, self.work / "copies")

    def lose_store_and_restore(self, copy):
        self.lab.stop("store")
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.lab.db) + suffix).unlink(missing_ok=True)
        shutil.copyfile(copy, self.lab.db)
        self.lab.start("store")

    def store_call(self, method, path, token, body=None):
        return backup.call(self.lab.urls["store"], method, path, token, self.lab.tls,
                           json.dumps(body) if body is not None else None)[0]

    def test_ack_alone_does_not_empty_the_spool(self):
        self.send()
        self.assertEqual(self.sender.spooled(), 1)
        self.assertEqual(self.sender.drain(), [(True, 1)])
        self.assertEqual(self.sender.spooled(), 1)

    def test_backup_releases_only_what_it_covers(self):
        self.send()
        self.pull()
        self.send()
        self.sender.drain()
        self.assertEqual(self.sender.spooled(), 1)

    def test_acked_after_backup_survives_store_loss(self):
        first = self.send()
        copy, _ = self.pull()
        second = self.send()
        self.lose_store_and_restore(copy)
        self.assertNotIn(second, self.lab.ids())
        self.sender.drain()
        self.assertEqual(sorted(self.lab.ids()), sorted([first, second]))
        # A copy predates its own watermark, so after a restore even `first` waits for one more backup.
        self.assertEqual(self.sender.spooled(), 2)
        self.pull()
        self.sender.drain()
        self.assertEqual(self.sender.spooled(), 0)

    def test_stale_claim_cannot_cover_a_reused_row(self):
        self.send()
        copy, through = self.pull()
        lost = self.send()
        self.lose_store_and_restore(copy)
        other = Sender(str(self.work / "other.db"), [self.lab.urls["a"]], self.lab.tokens["write"], str(self.lab.cert))
        newcomer = event()
        other.enqueue(newcomer)
        self.assertTrue(other.deliver(newcomer)[0])
        claim = dict(through=through + 1, id=lost)
        self.assertEqual(self.store_call("POST", "/backup-ack", self.cfg["backup_token"], claim), 409)

    def test_backup_routes_are_internal_and_role_separated(self):
        # Changed 2026-12-06 with the role split: the collectors' upstream tokens no longer reach journal routes.
        self.assertEqual(self.store_call("GET", "/changes/0", self.lab.tokens["read"]), 403)
        self.assertEqual(self.store_call("GET", "/changes/0", self.lab.tokens["upstream_write"]), 403)
        self.assertEqual(self.store_call("GET", "/changes/0", self.lab.tokens["upstream_read"]), 403)
        self.assertEqual(self.store_call("POST", "/backup-ack", self.lab.tokens["upstream_read"], {}), 403)
        self.assertEqual(self.store_call("POST", "/backup-ack", self.lab.tokens["upstream_write"], {}), 403)
        self.assertEqual(self.store_call("POST", "/backup-ack", self.lab.tokens["replication"], {}), 403)
        self.assertEqual(self.store_call("POST", "/backup-ack", self.cfg["backup_token"], {}), 400)
        status, _ = backup.call(self.lab.urls["a"], "GET", "/changes/0", self.lab.tokens["read"], self.lab.tls)
        self.assertEqual(status, 404)

    def test_summary_totals_equal_a_full_scan(self):
        def check():
            with contextlib.closing(sqlite3.connect(self.lab.db)) as db:
                scan = db.execute("SELECT count(*), coalesce(sum(denied),0), max(heartbeat) FROM events").fetchone()
                self.assertEqual(db.execute("SELECT events, denied, heartbeat FROM totals").fetchone(), scan)
            summary = self.lab.summary("a")[1]
            self.assertEqual((summary["events"], summary["alerts"]), scan[:2])
            return summary

        self.assertEqual(check()["observation"], "unknown")
        self.send()
        copy, _ = self.pull()
        for action, result in (("test", "denied"), ("heartbeat", "ok"), ("test", "ok")):
            item = dict(event(action), result=result)
            self.sender.enqueue(item)
            self.assertTrue(self.sender.deliver(item)[0])
            self.assertTrue(self.sender.deliver(item)[0])  # a duplicate must not be counted
        self.assertEqual(check()["observation"], "active")
        self.lose_store_and_restore(copy)
        self.assertEqual(check()["events"], 1)

    def test_idle_journal_is_not_copied_again(self):
        self.send()
        first, through = self.pull()
        self.assertEqual(self.pull(), (first, None))
        self.assertEqual(len(list((self.work / "copies").glob("events-*.db"))), 1)
        self.send()
        self.assertEqual(self.pull()[1], through + 1)

    def test_restored_journal_is_copied_again(self):
        self.send()
        copy, through = self.pull()
        self.lose_store_and_restore(copy)
        self.assertEqual(self.pull()[1], through)

    def test_empty_journal_can_be_backed_up(self):
        self.assertEqual(self.pull()[1], 0)

    def test_healthcheck_sees_a_dead_store_behind_a_live_collector(self):
        cfg = dict(role="collector", bind="127.0.0.1", port=int(self.lab.urls["a"].rsplit(":", 1)[1]),
                   ca=str(self.lab.cert), read_token=self.lab.tokens["read"])
        self.assertTrue(healthcheck.check(cfg)[0])
        self.lab.stop("store")
        self.assertFalse(healthcheck.check(cfg)[0])


if __name__ == "__main__":
    unittest.main()
