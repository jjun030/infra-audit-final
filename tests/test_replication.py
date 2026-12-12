"""Failover and convergence of two stores, over loopback TLS processes."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)

import backup  # noqa: E402
import healthcheck  # noqa: E402
import service  # noqa: E402
from experiment import Lab, event, free_port  # noqa: E402
from sender import Sender  # noqa: E402


class Replication(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-replica-")
        self.work = Path(self.temp.name)
        self.lab = Lab(self.work)
        self.urls = {name: f"https://127.0.0.1:{free_port()}" for name in ("primary", "replica", "collector")}
        self.procs = {}
        for name in self.urls:
            self.start(name)
        self.sender = Sender(str(self.work / "spool.db"), [self.urls["collector"]], self.lab.tokens["write"], str(self.lab.cert))

    def start(self, name):
        tokens, stores = self.lab.tokens, [self.urls["primary"], self.urls["replica"]]
        cfg = dict(bind="127.0.0.1", port=int(self.urls[name].rsplit(":", 1)[1]), ca=str(self.lab.cert),
                   cert=str(self.lab.cert), key=str(self.lab.key), heartbeat_timeout=30, cache_ttl=0)
        if name == "collector":
            cfg.update(role="collector", stores=stores, read_token=tokens["read"], write_token=tokens["write"],
                       upstream_read=tokens["upstream_read"], upstream_write=tokens["upstream_write"])
        else:
            cfg.update(role="store", db=str(self.work / f"{name}.db"), sync_interval=.2,
                       peers=[url for url in stores if url != self.urls[name]],
                       read_token=tokens["upstream_read"], write_token=tokens["upstream_write"],
                       replication_token=tokens["replication"], backup_token=tokens["backup"])
        self.cfg = cfg
        path = self.work / f"{name}.json"
        path.write_text(json.dumps(cfg))
        self.procs[name] = subprocess.Popen([sys.executable, "app/service.py", str(path)], stdout=subprocess.DEVNULL)
        for _ in range(150):
            try:
                if service.request(self.urls[name] + "/health", "GET", "", context=self.lab.tls)[0] == 200:
                    return
            except OSError:
                time.sleep(.05)
        self.fail(f"{name} did not start")

    def kill(self, name, wipe=False):
        proc = self.procs.pop(name)
        proc.kill()
        proc.wait(10)
        if wipe:
            for suffix in ("", "-wal", "-shm"):
                (self.work / f"{name}.db{suffix}").unlink(missing_ok=True)

    def tearDown(self):
        for name in list(self.procs):
            self.kill(name)
        self.temp.cleanup()

    def ids(self, name):
        with closing(sqlite3.connect(self.work / f"{name}.db")) as db:
            return {row[0] for row in db.execute("SELECT id FROM events")}

    def send(self, count):
        out = set()
        for _ in range(count):
            item = event()
            self.sender.enqueue(item)
            self.assertTrue(self.sender.deliver(item)[0])
            out.add(item["id"])
        return out

    def eventually(self, check):
        for _ in range(150):
            if check():
                return
            time.sleep(.1)
        self.fail("did not converge")

    def backup(self):
        cfg = dict(stores=[self.urls["primary"], self.urls["replica"]], ca=str(self.lab.cert),
                   backup_token=self.lab.tokens["backup"])
        return backup.run(cfg, self.work / "copies")

    def test_only_the_backup_releases_the_spool(self):
        sent = self.send(5)
        self.eventually(lambda: self.ids("replica") >= sent)
        time.sleep(1)  # several replication passes
        self.sender.drain()
        self.assertEqual(self.sender.spooled(), 5)
        self.backup()
        self.eventually(lambda: self.sender.drain() is not None and self.sender.spooled() == 0)

    def test_losing_both_stores_after_replication_loses_nothing(self):
        backed = self.send(4)
        self.backup()
        self.sender.drain()
        self.assertEqual(self.sender.spooled(), 0)
        late = self.send(6)
        self.eventually(lambda: self.ids("replica") >= late)
        self.sender.drain()
        self.kill("primary", wipe=True)
        self.kill("replica", wipe=True)
        with closing(sqlite3.connect(self.work / "copies" / "events-mirror.db")) as source:
            with closing(sqlite3.connect(self.work / "primary.db")) as copy:
                source.backup(copy)
        self.start("primary")
        self.start("replica")
        self.assertEqual(self.ids("primary"), backed)
        self.sender.drain()
        self.eventually(lambda: self.ids("replica") == backed | late)

    def test_writes_continue_without_the_primary_and_return_to_it(self):
        before = self.send(4)
        self.eventually(lambda: self.ids("replica") >= before)
        self.kill("primary")
        during = self.send(6)
        self.assertTrue(self.ids("replica") >= during)
        self.sender.drain()
        self.assertGreaterEqual(self.sender.spooled(), 6)  # one copy only, so still retained
        self.start("primary")
        self.eventually(lambda: self.ids("primary") == before | during)
        self.backup()
        self.eventually(lambda: self.sender.drain() is not None and self.sender.spooled() == 0)

    def test_a_wiped_primary_is_rebuilt_from_the_replica(self):
        sent = self.send(8)
        self.eventually(lambda: self.ids("replica") >= sent)
        self.kill("primary", wipe=True)
        self.start("primary")
        self.eventually(lambda: self.ids("primary") == sent)
        later = self.send(3)
        self.eventually(lambda: self.ids("replica") == sent | later)

    def test_backup_is_incremental_and_survives_one_dead_store(self):
        first = self.send(5)
        self.eventually(lambda: self.ids("replica") >= first)
        cfg = dict(stores=[self.urls["primary"], self.urls["replica"]], ca=str(self.lab.cert),
                   backup_token=self.lab.tokens["backup"])
        folder = self.work / "copies"
        self.assertEqual(backup.run(cfg, folder)["received"], 10)
        self.assertEqual(backup.run(cfg, folder)["received"], 0)
        self.kill("primary")
        second = self.send(2)
        self.assertEqual(backup.run(cfg, folder)["received"], 2)
        copy = backup.full_copy(folder / "events-mirror.db", folder)
        with closing(sqlite3.connect(copy)) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM events")}, first | second)

    def test_health_reports_a_store_hidden_by_failover(self):
        cfg = json.loads((self.work / "collector.json").read_text())
        self.assertTrue(healthcheck.check(cfg)[0])
        self.kill("primary")
        ready, detail = healthcheck.check(cfg)
        self.assertFalse(ready)
        self.assertIn("store-1", detail)

    def test_paging_crosses_page_boundaries(self):
        self.kill("replica", wipe=True)
        rows = service.PAGE * 2 + 7
        with service.dbopen(self.work / "primary.db") as db:
            for number in range(rows):
                item = event()
                db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (item["id"], service.pack(item), time.time(), None, 0))
        self.start("replica")
        self.eventually(lambda: len(self.ids("replica")) == rows)


if __name__ == "__main__":
    unittest.main()
