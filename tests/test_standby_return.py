"""The ordinary sender, an isolated standby and the existing dashboard through a full outage and replay."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
from experiment import Lab, event, free_port
import service
from sender import Sender

spec = importlib.util.spec_from_file_location("standby_return_run", ROOT / "tools/return-test/run.py")
exercise = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exercise)

# Execute the deployed page's actual submit handler against the real loopback read-only bridge.
# This DOM fixture reads textContent. Browsers and screenshots are used in the two-device run.
DOM = """
const vm = require('node:vm');
(async () => {
  const address = process.argv[1];
  const html = await (await fetch(address)).text();
  const script = html.match(/<script>([\\s\\S]*?)<\\/script>/)[1];
  const elements = Object.fromEntries(['form','#count','#alerts','#state','#stamp','#token']
    .map(key => [key, {value: '', textContent: ''}]));
  const document = {querySelector: key => elements[key]};
  elements['#token'].value = 'local-readonly';
  vm.runInNewContext(script, {document, fetch: (path, opts) => fetch(new URL(path, address),
    {headers: {...opts.headers, 'Sec-Fetch-Site':'same-origin'}})});
  await elements.form.onsubmit({preventDefault(){}});
  if (!/^\\d+$/.test(String(elements['#count'].textContent))) throw Error('missing display count');
  console.log(elements['#count'].textContent);
})().catch(e => { console.error(e); process.exitCode = 1; });
"""


class StandbyReturn(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.school = Lab(self.root)
        self.addCleanup(self.school.close)
        self.mac = self.root / "mac"
        server, self.pair = exercise.standby(self.mac, "127.0.0.1", "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.client = dict(collectors={"collector-1": self.school.urls["a"], "collector-2": self.school.urls["b"]},
                           ca=str(self.school.cert), read_token=self.school.tokens["read"],
                           write_token=self.school.tokens["write"])
        self.settings = dict(endpoints=list(self.client["collectors"].values()), token=self.client["write_token"],
                             ca=self.client["ca"], standby={**self.pair, "ca": str(self.mac / "ca.pem")})
        self.school.start("store")

    def query(self, session):
        with contextlib.closing(sqlite3.connect(self.school.db.as_uri() + "?mode=ro", uri=True)) as db:
            return [r[0] for r in db.execute("SELECT id FROM events WHERE json_extract(CAST(body AS TEXT),"
                                              "'$.session')=? ORDER BY id", (session,))]

    @unittest.skipUnless(shutil.which("node"), "Node 18+ is required for the dashboard JavaScript exercise")
    def test_cli_outage_automatic_return_and_fresh_worker_replay(self):
        self.exercise_path(original=False)

    @unittest.skipUnless(shutil.which("node"), "Node 18+ is required for the dashboard JavaScript exercise")
    def test_cli_merges_five_existing_rows_without_regenerating_them(self):
        self.exercise_path(original=True)

    def exercise_path(self, original):
        from unittest.mock import patch
        port = free_port()
        bridge = exercise.dashboard_bridge.build(self.client, "collector-2", port)
        self.addCleanup(bridge.server_close)
        thread = threading.Thread(target=bridge.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(bridge.shutdown)

        def view(_label):
            value = subprocess.check_output(["node", "-e", DOM, f"http://127.0.0.1:{port}/"], text=True, timeout=20)
            return int(value.strip())

        def network(instruction):
            for collector in ("a", "b"):
                if instruction.startswith(("[2]", "[4]")):
                    self.school.start(collector, ttl=2)
                elif instruction.startswith("[3]"):
                    self.school.stop(collector)

        dest = self.root / "windows-role"
        dest.mkdir()
        session = self.pair["run"]
        with contextlib.ExitStack() as stack:
            if original:
                session = "archive-fixture-only"
                rows = [event(session=session) for _ in range(5)]
                for row in rows:
                    service.record(self.mac / "events.db", row)
                stamps = {r["id"]: r["at"] for r in rows}
                stack.enter_context(patch.object(exercise, "previous_reference", return_value=(session, stamps)))
                self.pair["original"] = True
            report = exercise.run(self.pair, self.client, dest, self.query, view, network, scope="linux-loopback")
        self.assertEqual(report["event_session"], session)
        self.assertEqual(report["foreground_pending_after_ack"], None if original else 0)
        self.assertTrue(report["passed"])
        self.assertEqual([report[k] for k in ("dashboard_before", "dashboard_after", "dashboard_after_repeat")], [1, 6, 6])
        ids = sorted(report["ids"])
        for key in ("mac_ids_before_reconnect", "school_ids_after_return", "school_ids_after_repeat"):
            self.assertEqual(ids, sorted(report[key]))
        with service.dbopen(self.mac / "events.db") as mac, service.dbopen(self.school.db) as school:
            self.assertEqual(mac.execute("SELECT body FROM events ORDER BY id").fetchall(),
                             school.execute("SELECT body FROM events WHERE json_extract(CAST(body AS TEXT),"
                                            "'$.session')=? ORDER BY id", (session,)).fetchall())
        if not original and (output := os.environ.get("AUDITLAB_RETURN_EVIDENCE")):
            exercise.save(Path(output), report)

    def test_conflict_or_refused_read_does_not_advance_checkpoint(self):
        self.school.start("a")
        first, conflicting = event(), event()
        for item in (first, conflicting):
            service.record(self.mac / "events.db", item)
        service.record(self.school.db, {**conflicting, "result": "denied"})
        path = self.root / "sync.db"
        worker = Sender(str(path), **self.settings)
        with self.assertRaisesRegex(RuntimeError, "409"):
            worker.sync_standby_page()
        with service.dbopen(path) as db:
            self.assertEqual(db.execute("SELECT position FROM standby_cursor").fetchone(), (0,))
        self.assertCountEqual(self.school.ids(), [first["id"], conflicting["id"]])
        worker.standby_read = "different-test-token"
        with self.assertRaisesRegex(RuntimeError, "403"):
            worker.sync_standby_page()

    def test_default_retention_and_durable_checkpoint(self):
        path = str(self.root / "normal.db")
        writer = Sender(path, **self.settings)
        item = event()
        self.assertTrue(writer.enqueue(item)["kept"])
        self.assertTrue(writer.deliver(item)[0])
        self.assertEqual(writer.last_endpoint, self.pair["url"])
        with service.dbopen(self.mac / "events.db") as db:
            db.execute("INSERT OR REPLACE INTO backup_mark VALUES (1,100)")
        self.assertTrue(writer.deliver(item)[0])
        self.assertEqual(writer.spooled(), 1)
        self.school.start("b")
        self.assertEqual(writer.sync_standby_page(), 1)
        restarted = Sender(path, **self.settings)
        self.assertEqual(restarted.sync_standby_page(), 0)
        self.assertEqual(self.school.ids(), [item["id"]])

    def test_archive_reads_original_bodies_and_rejects_mismatched_reference(self):
        from unittest.mock import patch
        items = [event(session="archive-fixture") for _ in range(5)]
        for item in items:
            service.record(self.mac / "events.db", item)
        stamps = {r["id"]: r["at"] for r in items}
        with patch.object(exercise, "previous_reference", return_value=("archive-fixture", stamps)):
            self.assertCountEqual(exercise.original_rows(self.mac / "events.db"), items)
            stamps[items[0]["id"]] = "wrong"
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                exercise.original_rows(self.mac / "events.db")
        with self.assertRaises(sqlite3.OperationalError):
            exercise.original_rows(self.mac / "missing.db")
        self.assertFalse((self.mac / "missing.db").exists())
