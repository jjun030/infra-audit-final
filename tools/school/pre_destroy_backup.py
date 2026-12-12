"""Copy the store journal to this PC before the approved destroy, and reconcile it with the raw run files."""
import base64
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

work = Path(__file__).resolve().parent
sys.path.insert(0, str(work))
import nodes  # noqa: E402

script = ("import sqlite3\n"
          "s=sqlite3.connect('file:/var/lib/infra-audit/events.db?mode=ro',uri=True)\n"
          "d=sqlite3.connect('/root/auditlab-final.db')\ns.backup(d)\nd.close()")
nodes.ssh("store", "sudo", "python3", "-c", script)
data = base64.b64decode(nodes.ssh("store", "sudo", "base64", "-w0", "/root/auditlab-final.db").stdout)
target = work / "pre-destroy-events.db"
target.write_bytes(data)
with closing(sqlite3.connect(target)) as db:
    print("integrity", db.execute("PRAGMA integrity_check").fetchone()[0])
    have = {r[0] for r in db.execute("SELECT id FROM events")}
print("events in backup", len(have), "bytes", len(data), "sha256", hashlib.sha256(data).hexdigest())

wanted, runs = set(), 0
for path in (nodes.ROOT / "evidence" / "school" / "raw").glob("*/ids.json"):
    wanted |= set(json.loads(path.read_text())["stored"])
    runs += 1
print("runs", runs, "ids recorded as stored", len(wanted), "absent from final backup", len(wanted - have))
