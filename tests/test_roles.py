"""Internal credentials are split by role (added 2026-12-06, local only: fake tokens, loopback TLS processes).

Writes the allow/deny table to evidence/local/24-role-matrix.json when AUDITLAB_WRITE_EVIDENCE=1.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools")]
os.chdir(ROOT)

import backup  # noqa: E402
import service  # noqa: E402
from experiment import Lab, event  # noqa: E402

# Which credential each role holds, and what it must (True) or must not (False) be able to do at the store.
EXPECTED = {
    "collector record (upstream_write)": {"events": True, "summary": False, "changes": False, "backup-ack": False},
    "collector totals (upstream_read)": {"events": False, "summary": True, "changes": False, "backup-ack": False},
    "replica (replication)": {"events": False, "summary": False, "changes": True, "backup-ack": False},
    "backup (backup)": {"events": False, "summary": False, "changes": True, "backup-ack": True},
    "agent write (write, collector only)": {"events": False, "summary": False, "changes": False, "backup-ack": False},
    "dashboard read (read, collector only)": {"events": False, "summary": False, "changes": False, "backup-ack": False},
}
TOKEN = {"collector record (upstream_write)": "upstream_write", "collector totals (upstream_read)": "upstream_read",
         "replica (replication)": "replication", "backup (backup)": "backup",
         "agent write (write, collector only)": "write", "dashboard read (read, collector only)": "read"}


class Roles(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="auditlab-roles-")
        self.lab = Lab(Path(self.temp.name))
        self.lab.start("store")
        self.lab.start("a")

    def tearDown(self):
        self.lab.close()
        self.temp.cleanup()

    def store(self, method, path, token, body=None):
        return backup.call(self.lab.urls["store"], method, path, token, self.lab.tls,
                           json.dumps(body) if body is not None else None)[0]

    def attempt(self, route, token):
        """True when the store accepted the credential for that route (any answer but 403)."""
        if route == "events":
            status = self.store("POST", "/events", token, event(session="roles"))
        elif route == "summary":
            status = self.store("GET", "/summary", token)
        elif route == "changes":
            status = self.store("GET", "/changes/0", token)
        else:
            # A well-formed claim for a row that exists, so an allowed token gets 200, never a schema 400.
            with service.dbopen(self.lab.db) as db:
                row, ident = db.execute("SELECT rowid, id FROM events ORDER BY rowid LIMIT 1").fetchone()
            status = self.store("POST", "/backup-ack", token, {"through": row, "id": ident})
        return status != 403, status

    def test_role_matrix(self):
        # One event first, so /changes has a row and /backup-ack has something real to confirm.
        self.assertEqual(self.store("POST", "/events", self.lab.tokens["upstream_write"], event()), 201)
        table = {}
        for role, expected in EXPECTED.items():
            table[role] = {}
            for route, allowed in expected.items():
                ok, status = self.attempt(route, self.lab.tokens[TOKEN[role]])
                table[role][route] = {"allowed": ok, "status": status}
                self.assertEqual(ok, allowed, f"{role} on {route}: HTTP {status}")
        if os.environ.get("AUDITLAB_WRITE_EVIDENCE") == "1":
            out = ROOT / "evidence" / "local" / "24-role-matrix.json"
            out.write_text(json.dumps({"scope": "local loopback, fake tokens, code of 2026-12-06; not the school deployment",
                                       "store_routes": table}, ensure_ascii=False, indent=1), encoding="utf-8")

    def test_collector_keeps_its_own_two_routes(self):
        item = event()
        self.assertEqual(service.request(self.lab.urls["a"] + "/events", "POST", self.lab.tokens["write"], item,
                                         context=self.lab.tls)[0], 201)
        self.assertEqual(self.lab.summary("a")[0], 200)
        self.assertEqual(self.lab.summary("a", "write")[0], 403)
        # The collector exposes no journal route at all.
        self.assertEqual(backup.call(self.lab.urls["a"], "GET", "/changes/0", self.lab.tokens["backup"], self.lab.tls)[0], 404)

    def test_backup_runs_with_its_single_token(self):
        self.store("POST", "/events", self.lab.tokens["upstream_write"], event())
        result = backup.run(dict(store=self.lab.urls["store"], ca=str(self.lab.cert), backup_token=self.lab.tokens["backup"]),
                            Path(self.temp.name) / "copies")
        self.assertEqual(result["received"], 1)
        with service.dbopen(self.lab.db) as db:
            self.assertEqual(db.execute("SELECT through FROM backup_mark").fetchone()[0], 1)


class LegacyStoreConfig(unittest.TestCase):
    """A store config from before the split (only read_token/write_token) still serves replication and backup."""

    def test_old_config_still_works(self):
        with tempfile.TemporaryDirectory(prefix="auditlab-legacy-") as folder:
            lab = Lab(Path(folder))
            original = lab.start

            def legacy_start(name, ttl=0):
                original(name, ttl)
                if name == "store":
                    cfg = json.loads((lab.work / "store.json").read_text())
                    cfg.pop("replication_token")
                    cfg.pop("backup_token")
                    (lab.work / "store.json").write_text(json.dumps(cfg))
                    lab.stop("store")
                    import subprocess
                    lab.procs["store"] = subprocess.Popen([sys.executable, "app/service.py", lab.work / "store.json"],
                                                          stdout=subprocess.DEVNULL)
                    for _ in range(100):
                        try:
                            if service.request(lab.urls["store"] + "/health", "GET", "", context=lab.tls)[0] == 200:
                                return
                        except OSError:
                            import time
                            time.sleep(.05)
            try:
                legacy_start("store")
                call = lambda method, path, token, body=None: backup.call(
                    lab.urls["store"], method, path, token, lab.tls, json.dumps(body) if body else None)[0]
                self.assertEqual(call("POST", "/events", lab.tokens["upstream_write"], event()), 201)
                result = backup.run(dict(store=lab.urls["store"], ca=str(lab.cert),
                                         upstream_read=lab.tokens["upstream_read"], upstream_write=lab.tokens["upstream_write"]),
                                    Path(folder) / "copies")
                self.assertEqual(result["received"], 1)
                self.assertEqual(call("GET", "/changes/0", lab.tokens["backup"]), 403)
            finally:
                lab.close()


if __name__ == "__main__":
    unittest.main()
